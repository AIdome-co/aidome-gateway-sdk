import { randomUUID } from "node:crypto";
import type { MCPConfig } from "./config.js";
import {
  MCPRemoteError,
  PolicyDeniedError,
  ProtocolError,
  UnsupportedCapabilityError,
  ValidationError,
} from "./errors.js";
import { JSONTransport, buildURL } from "./transport.js";

const ALLOWED_METHODS = new Set(["tools/list", "tools/call", "resources/list", "resources/read"]);
const SLUG = /^[A-Za-z0-9_-]{1,128}$/;
const TOOL_NAME = /^[A-Za-z0-9_.:-]{1,256}$/;

export interface MCPTool {
  readonly name: string;
  readonly serverSlug: string;
  readonly title?: string;
  readonly description: string;
  readonly inputSchema: Record<string, unknown>;
  readonly outputSchema?: Record<string, unknown>;
  /** Untrusted descriptive hints. Never use these values for authorization. */
  readonly annotations?: MCPToolAnnotations;
  readonly extra: Readonly<Record<string, unknown>>;
}

export interface MCPToolAnnotations {
  readonly readOnlyHint?: boolean;
  readonly destructiveHint?: boolean;
  readonly idempotentHint?: boolean;
  readonly openWorldHint?: boolean;
}

export interface MCPResource {
  readonly uri: string;
  readonly [key: string]: unknown;
}

export interface JSONRPCResult {
  readonly jsonrpc: "2.0";
  readonly id: string;
  readonly result?: unknown;
  readonly error?: { code: number; message: string; data?: unknown };
}

function validateSlug(slug: string): string {
  if (!SLUG.test(slug)) throw new ValidationError("MCP server slug is invalid");
  return slug;
}

function validateToolName(name: string): string {
  if (!TOOL_NAME.test(name)) throw new ValidationError("MCP tool name is invalid");
  return name;
}

function parseRPC(body: unknown, id: string): unknown {
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new ProtocolError("MCP response did not match the request", { code: "invalid_jsonrpc_response", requestId: id });
  }
  const value = body as Record<string, unknown>;
  if (value.jsonrpc !== "2.0" || value.id !== id || ("result" in value) === ("error" in value)) {
    throw new ProtocolError("MCP response did not match the request", { code: "invalid_jsonrpc_response", requestId: id });
  }
  if ("error" in value) {
    const error = value.error;
    if (typeof error !== "object" || error === null || Array.isArray(error)) {
      throw new ProtocolError("MCP returned a malformed JSON-RPC error", { code: "invalid_jsonrpc_error", requestId: id });
    }
    const rpcError = error as Record<string, unknown>;
    if (typeof rpcError.code !== "number" || !Number.isInteger(rpcError.code) || typeof rpcError.message !== "string") {
      throw new ProtocolError("MCP returned a malformed JSON-RPC error", { code: "invalid_jsonrpc_error", requestId: id });
    }
    const message = rpcError.message.toLowerCase();
    if (rpcError.code === -32000 && /policy denied|blocked by policy/.test(message)) {
      throw new PolicyDeniedError("MCP operation was denied by Gateway policy", { statusCode: 200, requestId: id, rpcCode: rpcError.code });
    }
    throw new MCPRemoteError("MCP endpoint returned a JSON-RPC error", { statusCode: 200, requestId: id, rpcCode: rpcError.code });
  }
  return value.result;
}

function parseTools(value: unknown, slug: string): MCPTool[] {
  if (typeof value !== "object" || value === null || Array.isArray(value) || !Array.isArray((value as { tools?: unknown }).tools)) {
    throw new ProtocolError("MCP tools/list result had an unexpected shape", { code: "invalid_tools_list" });
  }
  return ((value as { tools: unknown[] }).tools).map((item): MCPTool => {
    if (typeof item !== "object" || item === null || Array.isArray(item)) {
      throw new ProtocolError("MCP tools/list returned an invalid tool", { code: "invalid_tool" });
    }
    const tool = item as Record<string, unknown>;
    if (typeof tool.name !== "string") throw new ProtocolError("MCP tools/list returned an invalid tool", { code: "invalid_tool" });
    const prefix = `${slug}__`;
    const name = tool.name.startsWith(prefix) ? tool.name.slice(prefix.length) : tool.name;
    const schema = tool.inputSchema ?? tool.input_schema ?? {};
    if (typeof schema !== "object" || schema === null || Array.isArray(schema)) {
      throw new ProtocolError("MCP tool input schema was not an object", { code: "invalid_tool" });
    }
    const description = typeof tool.description === "string" ? tool.description : "";
    if (tool.title !== undefined && typeof tool.title !== "string") {
      throw new ProtocolError("MCP tool title was invalid", { code: "invalid_tool" });
    }
    const outputSchema = tool.outputSchema ?? tool.output_schema;
    if (outputSchema !== undefined && (typeof outputSchema !== "object" || outputSchema === null || Array.isArray(outputSchema))) {
      throw new ProtocolError("MCP tool output schema was invalid", { code: "invalid_tool" });
    }
    const rawAnnotations = tool.annotations;
    let annotations: MCPToolAnnotations | undefined;
    if (rawAnnotations !== undefined) {
      if (typeof rawAnnotations !== "object" || rawAnnotations === null || Array.isArray(rawAnnotations)) {
        throw new ProtocolError("MCP tool annotations were invalid", { code: "invalid_tool" });
      }
      const a = rawAnnotations as Record<string, unknown>;
      for (const key of ["readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"] as const) {
        if (a[key] !== undefined && typeof a[key] !== "boolean") {
          throw new ProtocolError("MCP tool annotation hint was invalid", { code: "invalid_tool" });
        }
      }
      annotations = Object.freeze({
        ...(typeof a.readOnlyHint === "boolean" ? { readOnlyHint: a.readOnlyHint } : {}),
        ...(typeof a.destructiveHint === "boolean" ? { destructiveHint: a.destructiveHint } : {}),
        ...(typeof a.idempotentHint === "boolean" ? { idempotentHint: a.idempotentHint } : {}),
        ...(typeof a.openWorldHint === "boolean" ? { openWorldHint: a.openWorldHint } : {}),
      });
    }
    const extra = Object.fromEntries(Object.entries(tool).filter(([key]) => ![
      "name", "title", "description", "inputSchema", "input_schema", "outputSchema", "output_schema", "annotations", "_origin",
    ].includes(key)));
    return Object.freeze({
      name, serverSlug: slug, description, inputSchema: schema as Record<string, unknown>,
      ...(typeof tool.title === "string" ? { title: tool.title } : {}),
      ...(outputSchema ? { outputSchema: outputSchema as Record<string, unknown> } : {}),
      ...(annotations ? { annotations } : {}), extra: Object.freeze(extra),
    });
  });
}

function parseResources(value: unknown): MCPResource[] {
  if (typeof value !== "object" || value === null || Array.isArray(value) || !Array.isArray((value as { resources?: unknown }).resources)) {
    throw new ProtocolError("MCP resources/list result had an unexpected shape", { code: "invalid_resources_list" });
  }
  const resources = (value as { resources: unknown[] }).resources;
  if (!resources.every((item) => typeof item === "object" && item !== null && !Array.isArray(item) && typeof (item as { uri?: unknown }).uri === "string")) {
    throw new ProtocolError("MCP resources/list returned an invalid resource", { code: "invalid_resource" });
  }
  return resources as MCPResource[];
}

export class MCPAdminClient {
  readonly #config: MCPConfig;
  readonly #transport: JSONTransport;

  constructor(config: MCPConfig, fetchImpl?: typeof globalThis.fetch) {
    this.#config = config;
    this.#transport = new JSONTransport(config, fetchImpl);
  }

  async listServers(options: { signal?: AbortSignal } = {}): Promise<Record<string, unknown>[]> {
    const value = await this.#transport.request("GET", `${buildURL(this.#config.baseURL, "api", "gateway", "mcp", "admin", "servers")}/`, options);
    if (!Array.isArray(value) || !value.every((item) => typeof item === "object" && item !== null && !Array.isArray(item))) {
      throw new ProtocolError("MCP admin server list had an unexpected shape", { code: "invalid_admin_server_list" });
    }
    return value as Record<string, unknown>[];
  }

  close(): void {
    this.#transport.close();
  }
}

export interface MCPRequestOptions {
  serverSlug?: string | undefined;
  signal?: AbortSignal | undefined;
}

export class MCPClient {
  readonly #config: MCPConfig;
  readonly #transport: JSONTransport;

  constructor(config: MCPConfig, fetchImpl?: typeof globalThis.fetch) {
    this.#config = config;
    this.#transport = new JSONTransport(config, fetchImpl);
  }

  async rpc(method: string, params: Record<string, unknown> = {}, options: MCPRequestOptions = {}): Promise<unknown> {
    if (!ALLOWED_METHODS.has(method)) throw new UnsupportedCapabilityError("MCP method is not enabled by this SDK");
    if (options.serverSlug !== undefined) options = { ...options, serverSlug: validateSlug(options.serverSlug) };
    if (["tools/list", "tools/call", "resources/read"].includes(method) && !options.serverSlug) {
      throw new ValidationError("This MCP operation requires a configured server slug");
    }
    let wireParams: Record<string, unknown> = {};
    if (method === "tools/call") {
      const name = params.name;
      const argumentsValue = params.arguments ?? {};
      if (typeof name !== "string") throw new ValidationError("MCP tool name is invalid");
      if (typeof argumentsValue !== "object" || argumentsValue === null || Array.isArray(argumentsValue)) {
        throw new ValidationError("MCP tool arguments must be an object");
      }
      wireParams = { name: `${options.serverSlug}__${validateToolName(name)}`, arguments: argumentsValue };
    } else if (method === "resources/read") {
      const uri = params.uri;
      if (typeof uri !== "string" || !uri || uri.length > 4096 || [...uri].some((char) => char.charCodeAt(0) < 32)) {
        throw new ValidationError("MCP resource URI is invalid");
      }
      wireParams = { uri, _server_slug: options.serverSlug };
    } else if (Object.keys(params).length > 0) {
      throw new ValidationError("MCP list operations do not accept custom parameters");
    }

    const id = randomUUID();
    const path = buildURL(this.#config.baseURL, "api", "gateway", "mcp", "proxy", ...(options.serverSlug ? [options.serverSlug] : [])) + "/";
    const body = { jsonrpc: "2.0", id, method, params: wireParams };
    const response = await this.#transport.request("POST", path, { body, signal: options.signal, requestId: id });
    return parseRPC(response, id);
  }

  async toolsList(serverSlug: string, options: { signal?: AbortSignal } = {}): Promise<MCPTool[]> {
    const slug = validateSlug(serverSlug);
    return parseTools(await this.rpc("tools/list", {}, { serverSlug: slug, signal: options.signal }), slug);
  }

  async toolsCall(serverSlug: string, name: string, args: Record<string, unknown> = {}, options: { signal?: AbortSignal } = {}): Promise<unknown> {
    return this.rpc("tools/call", { name, arguments: args }, { serverSlug, signal: options.signal });
  }

  async resourcesList(serverSlug?: string, options: { signal?: AbortSignal } = {}): Promise<MCPResource[]> {
    const value = await this.rpc("resources/list", {}, { ...(serverSlug ? { serverSlug } : {}), signal: options.signal });
    return parseResources(value);
  }

  async resourcesRead(serverSlug: string, uri: string, options: { signal?: AbortSignal } = {}): Promise<unknown> {
    return this.rpc("resources/read", { uri }, { serverSlug, signal: options.signal });
  }

  close(): void {
    this.#transport.close();
  }
}

/** Node's Gateway calls are Promise-based; the alias makes async intent explicit. */
export class AsyncMCPClient extends MCPClient {}
