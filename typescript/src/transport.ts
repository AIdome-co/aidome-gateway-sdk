import { resolveToken } from "./auth.js";
import type { GatewayConfig, MCPConfig, RetryPolicy } from "./config.js";
import {
  GatewayTimeoutError,
  GatewayError,
  IndeterminateOutcomeError,
  ProtocolError,
  TransportError,
  UnexpectedRedirectError,
  errorForHttpResponse,
} from "./errors.js";

export type TransportConfig = GatewayConfig | MCPConfig;
export type JSONValue = null | boolean | number | string | JSONValue[] | { [key: string]: JSONValue };

export function buildURL(baseURL: string, ...segments: string[]): string {
  const base = baseURL.replace(/\/+$/, "");
  const encoded = segments.map((segment) => encodeURIComponent(segment)).join("/");
  return `${base}/${encoded}`;
}

function retryAfter(headers: Headers, maxSeconds: number): number | undefined {
  const value = headers.get("retry-after");
  if (!value) return undefined;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, Math.min(maxSeconds, seconds));
  const date = Date.parse(value);
  if (Number.isNaN(date)) return undefined;
  return Math.max(0, Math.min(maxSeconds, (date - Date.now()) / 1000));
}

function delay(policy: RetryPolicy, attempt: number, headers?: Headers): number {
  if (headers) {
    const serverDelay = retryAfter(headers, policy.maxDelaySeconds);
    if (serverDelay !== undefined) return serverDelay;
  }
  const cap = Math.min(policy.baseDelaySeconds * 2 ** attempt, policy.maxDelaySeconds);
  return cap ? cap * (0.5 + Math.random() * 0.5) : 0;
}

function requestId(headers: Headers): string | undefined {
  return headers.get("x-aidome-request-id") ?? headers.get("x-request-id") ?? undefined;
}

const SAFE_ERROR_VALUE = /^[A-Za-z0-9_.:-]{1,128}$/;

async function redactErrorResponse(response: Response): Promise<Response> {
  const text = await response.text();
  let code: string | undefined;
  try {
    const payload: unknown = text ? JSON.parse(text) : undefined;
    if (typeof payload === "object" && payload !== null && "error" in payload) {
      const error = (payload as { error?: unknown }).error;
      if (typeof error === "object" && error !== null && "code" in error) {
        const value = (error as { code?: unknown }).code;
        if (typeof value === "string" && SAFE_ERROR_VALUE.test(value)) code = value;
      }
    }
  } catch {
    // The native client receives only a safe generic error for malformed bodies.
  }
  const headers = new Headers({ "content-type": "application/json" });
  for (const name of ["x-aidome-request-id", "x-request-id", "request-id"]) {
    const value = response.headers.get(name);
    if (value && value.length <= 128 && SAFE_ERROR_VALUE.test(value)) headers.set(name, value);
  }
  const retryAfterValue = response.headers.get("retry-after");
  if (retryAfterValue && retryAfterValue.length <= 128) {
    if (SAFE_ERROR_VALUE.test(retryAfterValue)) {
      headers.set("retry-after", retryAfterValue);
    } else {
      const timestamp = Date.parse(retryAfterValue);
      if (Number.isFinite(timestamp)) headers.set("retry-after", new Date(timestamp).toUTCString());
    }
  }
  const requestID = headers.get("x-aidome-request-id") ?? headers.get("x-request-id") ?? headers.get("request-id");
  if (requestID) {
    headers.set("x-request-id", requestID);
    headers.set("request-id", requestID);
  }
  const error = { message: "Gateway request failed", ...(code ? { code } : {}) };
  return new Response(JSON.stringify({ error }), { status: response.status, headers });
}

async function boundedBody(response: Response, maxBytes: number, onDone: () => void): Promise<Response> {
  const length = response.headers.get("content-length");
  if (length && Number(length) > maxBytes) {
    await response.body?.cancel();
    onDone();
    throw new ProtocolError("Gateway response exceeded the configured size limit", { code: "response_too_large" });
  }
  if (!response.body) {
    onDone();
    return response;
  }
  const reader = response.body.getReader();
  let total = 0;
  let released = false;
  const release = (): void => {
    if (!released) {
      released = true;
      onDone();
    }
  };
  const stream = new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const next = await reader.read();
        if (next.done) {
          release();
          controller.close();
          return;
        }
        total += next.value.byteLength;
        if (total > maxBytes) {
          await reader.cancel();
          release();
          controller.error(new ProtocolError("Gateway response exceeded the configured size limit", { code: "response_too_large" }));
          return;
        }
        controller.enqueue(next.value);
      } catch (error) {
        release();
        controller.error(error);
      }
    },
    async cancel(reason) {
      await reader.cancel(reason);
      release();
    },
  });
  return new Response(stream, { status: response.status, statusText: response.statusText, headers: response.headers });
}

interface Waiter {
  resolve: (release: () => void) => void;
  reject: (error: unknown) => void;
  signal?: AbortSignal;
  abort?: () => void;
}

class Semaphore {
  #active = 0;
  readonly #limit: number;
  readonly #queue: Waiter[] = [];

  constructor(limit: number) {
    this.#limit = limit;
  }

  acquire(signal?: AbortSignal): Promise<() => void> {
    if (signal?.aborted) return Promise.reject(signal.reason);
    if (this.#active < this.#limit) {
      this.#active += 1;
      return Promise.resolve(this.#lease());
    }
    return new Promise((resolve, reject) => {
      const waiter: Waiter = { resolve, reject, ...(signal ? { signal } : {}) };
      waiter.abort = () => {
        const index = this.#queue.indexOf(waiter);
        if (index >= 0) this.#queue.splice(index, 1);
        reject(signal?.reason);
      };
      signal?.addEventListener("abort", waiter.abort, { once: true });
      this.#queue.push(waiter);
    });
  }

  #lease(): () => void {
    let released = false;
    return () => {
      if (released) return;
      released = true;
      const waiter = this.#queue.shift();
      if (waiter) {
        if (waiter.abort && waiter.signal) waiter.signal.removeEventListener("abort", waiter.abort);
        waiter.resolve(this.#lease());
      } else {
        this.#active -= 1;
      }
    };
  }
}

/** Fetch wrapper used by both direct calls and official provider clients. */
export function createGatewayFetch(config: TransportConfig, fetchImpl: typeof globalThis.fetch = config.fetch ?? globalThis.fetch): typeof globalThis.fetch {
  const origin = new URL(config.baseURL).origin;
  const semaphore = new Semaphore(config.maxConcurrency);
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const inputURL = input instanceof Request ? input.url : input.toString();
    const url = new URL(inputURL, config.baseURL);
    if (url.origin !== origin) throw new ProtocolError("Gateway request attempted to use a different origin");
    const inputHeaders = input instanceof Request ? input.headers : undefined;
    const headers = new Headers(init?.headers ?? inputHeaders);
    headers.delete("cookie");
    headers.delete("cookie2");
    headers.delete("proxy-authorization");
    const release = await semaphore.acquire(init?.signal ?? undefined);
    try {
      const response = await fetchImpl(input, {
        ...init,
        headers,
        credentials: "omit",
        redirect: "manual",
      });
      if (response.status >= 300 && response.status < 400) {
        await response.body?.cancel();
        release();
        throw new UnexpectedRedirectError("Gateway redirect was not followed", { statusCode: response.status });
      }
      let released = false;
      const releaseOnce = (): void => {
        if (!released) {
          released = true;
          release();
        }
      };
      const bounded = await boundedBody(response, config.maxResponseBytes, releaseOnce);
      return bounded.status >= 400 ? await redactErrorResponse(bounded) : bounded;
    } catch (error) {
      release();
      throw error;
    }
  };
}

export interface RequestOptions {
  body?: unknown;
  signal?: AbortSignal | undefined;
  requestId?: string | undefined;
}

export class JSONTransport {
  readonly config: TransportConfig;
  readonly #fetch: typeof globalThis.fetch;
  #closed = false;

  constructor(config: TransportConfig, fetchImpl?: typeof globalThis.fetch) {
    this.config = config;
    this.#fetch = createGatewayFetch(config, fetchImpl ?? config.fetch ?? globalThis.fetch);
  }

  async request(method: "GET" | "POST", url: string, options: RequestOptions = {}): Promise<unknown> {
    if (this.#closed) throw new TransportError("Gateway client is closed");
    const headers = new Headers({
      Accept: "application/json",
      Authorization: `Bearer ${resolveToken(this.config.tokenProvider)}`,
      "User-Agent": "aidome-gateway-sdk/0.2.0-dev",
    });
    if (options.requestId) headers.set("X-Request-ID", options.requestId);
    if (options.body !== undefined) headers.set("Content-Type", "application/json");
    const attempts = method === "GET" ? this.config.retryPolicy.maxAttempts : 1;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      const controller = new AbortController();
      const signal = options.signal ? AbortSignal.any([options.signal, controller.signal]) : controller.signal;
      const timer = setTimeout(() => controller.abort(), this.config.timeoutMs);
      try {
        const response = await this.#fetch(url, {
          method,
          headers,
          signal,
          ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
        });
        if (method === "GET" && [429, 500, 502, 503, 504].includes(response.status) && attempt + 1 < attempts) {
          await response.body?.cancel();
          await wait(delay(this.config.retryPolicy, attempt, response.headers), options.signal);
          continue;
        }
        const contentType = response.headers.get("content-type")?.split(";", 1)[0]?.trim().toLowerCase() ?? "";
        const content = await response.text();
        const requestID = requestId(response.headers);
        let payload: unknown;
        if (contentType === "application/json" || contentType.endsWith("+json")) {
          try {
            payload = content ? JSON.parse(content) as unknown : undefined;
          } catch {
            throw new ProtocolError("Gateway returned malformed JSON", { code: "malformed_json", requestId: requestID });
          }
        }
        if (!response.ok) {
          throw errorForHttpResponse(response.status, payload, requestID, retryAfter(response.headers, this.config.retryPolicy.maxDelaySeconds));
        }
        if (contentType !== "application/json" && !contentType.endsWith("+json")) {
          throw new ProtocolError("Gateway returned a non-JSON response", { code: "unexpected_content_type", requestId: requestID });
        }
        if (payload === undefined) throw new ProtocolError("Gateway returned an empty JSON response", { code: "empty_response", requestId: requestID });
        return payload;
      } catch (error) {
        if (options.signal?.aborted) throw error;
        if (controller.signal.aborted) {
          if (method === "POST") throw new IndeterminateOutcomeError("Gateway POST timed out after dispatch", options.requestId);
          throw new GatewayTimeoutError("Gateway request timed out");
        }
        if (error instanceof GatewayError) {
          throw error;
        }
        if (method === "GET" && attempt + 1 < attempts) {
          await wait(delay(this.config.retryPolicy, attempt), options.signal);
          continue;
        }
        if (method === "POST") throw new IndeterminateOutcomeError("Gateway POST outcome is unknown after transport failure", options.requestId);
        throw new TransportError("Gateway transport failed");
      } finally {
        clearTimeout(timer);
      }
    }
    throw new TransportError("Gateway GET retry budget was exhausted");
  }

  async *streamJSON(url: string, body: unknown, options: { signal?: AbortSignal } = {}): AsyncGenerator<unknown> {
    if (this.#closed) throw new TransportError("Gateway client is closed");
    const controller = new AbortController();
    const signal = options.signal ? AbortSignal.any([options.signal, controller.signal]) : controller.signal;
    const timer = setTimeout(() => controller.abort(), this.config.timeoutMs);
    let response: Response | undefined;
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    try {
      response = await this.#fetch(url, {
        method: "POST",
        headers: {
          Accept: "text/event-stream",
          Authorization: `Bearer ${resolveToken(this.config.tokenProvider)}`,
          "Content-Type": "application/json",
          "User-Agent": "aidome-gateway-sdk/0.2.0-dev",
        },
        body: JSON.stringify(body),
        signal,
      });
      if (response.status >= 300 && response.status < 400) {
        throw new UnexpectedRedirectError("Gateway redirect was not followed");
      }
      if (!response.ok) {
        let payload: unknown;
        try { payload = await response.json() as unknown; } catch { payload = undefined; }
        throw errorForHttpResponse(response.status, payload, requestId(response.headers), retryAfter(response.headers, this.config.retryPolicy.maxDelaySeconds));
      }
      if (!response.headers.get("content-type")?.toLowerCase().includes("text/event-stream") || !response.body) {
        throw new ProtocolError("Gateway returned a non-streaming response", { code: "unexpected_content_type" });
      }
      reader = response.body.getReader();
      const decoder = new TextDecoder();
      let pending = "";
      let bytes = 0;
      while (true) {
        const next = await reader.read();
        if (next.done) break;
        bytes += next.value.byteLength;
        if (bytes > this.config.maxResponseBytes) throw new ProtocolError("Gateway response exceeded the configured size limit", { code: "response_too_large" });
        pending += decoder.decode(next.value, { stream: true });
        let match: RegExpExecArray | null;
        while ((match = /\r?\n\r?\n/.exec(pending)) !== null) {
          const split = match.index;
          const event = pending.slice(0, split).replace(/\r/g, "");
          pending = pending.slice(split + match[0].length);
          const data = event.split("\n").filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n");
          if (!data) continue;
          if (data === "[DONE]") return;
          try { yield JSON.parse(data) as unknown; } catch {
            throw new ProtocolError("Gateway returned malformed SSE JSON", { code: "malformed_json" });
          }
        }
      }
      if (pending.trim()) throw new ProtocolError("Gateway returned an incomplete SSE event", { code: "malformed_sse" });
    } catch (error) {
      if (options.signal?.aborted) throw error;
      if (controller.signal.aborted) throw new GatewayTimeoutError("Gateway stream timed out");
      if (error instanceof GatewayError) throw error;
      throw new TransportError("Gateway stream transport failed");
    } finally {
      clearTimeout(timer);
      if (reader) await reader.cancel().catch(() => undefined);
      else await response?.body?.cancel().catch(() => undefined);
    }
  }

  close(): void {
    this.#closed = true;
  }
}

function wait(milliseconds: number, signal?: AbortSignal): Promise<void> {
  if (!milliseconds) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, milliseconds);
    signal?.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(signal.reason);
    }, { once: true });
  });
}
