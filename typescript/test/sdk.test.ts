import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import test from "node:test";
import { parseModel } from "../src/models.js";
import {
  AsyncMCPClient,
  AuthenticationError,
  ForbiddenError,
  GatewayClient,
  GatewayConfig,
  IndeterminateOutcomeError,
  MCPAdminClient,
  MCPClient,
  MCPConfig,
  MCPRemoteError,
  NotFoundError,
  PolicyDeniedError,
  ProtocolError,
  RetryPolicy,
  TransportError,
  UnexpectedRedirectError,
  ValidationError,
  createAnthropicClient,
  createOpenAIClient,
  extractStreamMetadata,
} from "../src/index.js";

const fixturePath = (name: string): string => resolve(process.cwd(), "..", "contracts", "fixtures", name);
const fixture = async (name: string): Promise<Record<string, unknown>> => JSON.parse(await readFile(fixturePath(name), "utf8")) as Record<string, unknown>;

function makeFetch(handler: (url: URL, init: RequestInit) => Response | Promise<Response>): typeof fetch {
  return async (input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> => {
    const raw = input instanceof Request ? input.url : input.toString();
    return handler(new URL(raw), init);
  };
}

function inferenceConfig(fetch: typeof globalThis.fetch, overrides: Partial<ConstructorParameters<typeof GatewayConfig>[0]> = {}): GatewayConfig {
  return new GatewayConfig({
    baseURL: "https://gateway.example.test/prefix/v1",
    tokenProvider: () => "inference-token",
    fetch,
    ...overrides,
  });
}

test("config rejects implicit, malformed, insecure, and duplicate-v1 URLs", () => {
  assert.throws(() => new GatewayConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "x" }), ValidationError);
  assert.throws(() => new GatewayConfig({ baseURL: "https://gateway.example.test/v1/v1", tokenProvider: () => "x" }), /exactly one/);
  assert.throws(() => new MCPConfig({ baseURL: "http://gateway.example.test", tokenProvider: () => "x", allowInsecureLoopback: true }), /loopback/);
  assert.throws(() => new GatewayConfig({ baseURL: "https://u:p@gateway.example.test/v1", tokenProvider: () => "x" }), /credentials/);
});

test("model metadata preserves nested IDs, filters sensitive extras, and encodes one segment", async () => {
  const seen: Array<{ path: string; authorization: string | null }> = [];
  const modelsFixture = await fixture("models.json");
  const modelFixture = await fixture("model.json");
  const fetch = makeFetch((url, init) => {
    seen.push({ path: url.pathname, authorization: new Headers(init.headers).get("authorization") });
    if (url.pathname.endsWith("/models")) {
      return Response.json(modelsFixture);
    }
    return Response.json(modelFixture);
  });
  const client = new GatewayClient(inferenceConfig(fetch));
  const modelList = await client.listModels();
  assert.deepEqual(modelList.data.map((model) => model.id), [
    "openrouter/mistralai/mistral-small-24b-instruct-2501",
    "aidome/workspace-chat",
  ]);
  const listed = modelList.data[0];
  assert.deepEqual(listed?.supportedParameters, ["tools", "temperature"]);
  assert.equal(listed?.pricing?.prompt, "0.000001");
  assert.equal(listed?.pricing?.completion, "0");
  const item = await client.getModel("openrouter/mistralai/mistral-small-24b-instruct-2501");
  client.close();
  assert.equal(item.id, "openrouter/mistralai/mistral-small-24b-instruct-2501");
  assert.deepEqual(seen, [
    { path: "/prefix/v1/models", authorization: "Bearer inference-token" },
    { path: "/prefix/v1/models/openrouter%2Fmistralai%2Fmistral-small-24b-instruct-2501", authorization: "Bearer inference-token" },
  ]);
});

test("model path traversal is rejected before the configured fetch", async () => {
  let calls = 0;
  const client = new GatewayClient(inferenceConfig(makeFetch(() => {
    calls += 1;
    return Response.json({ id: "fixture" });
  })));
  await assert.rejects(client.getModel("../admin"), ValidationError);
  client.close();
  assert.equal(calls, 0);
});

test("model parser preserves nested public metadata and distinguishes absent from zero pricing", async () => {
  const legacy = parseModel(await fixture("model.json"));
  const rich = parseModel(await fixture("model-rich.json"));
  assert.equal(legacy.pricing, undefined);
  assert.equal(rich.id, "openrouter/vendor/qualified-model");
  assert.equal(rich.pricing?.outputCostPer1k, 0);
  assert.deepEqual(rich.supportedParameters, ["tools", "temperature"]);
  assert.equal(rich.contextLength, 32000);
  assert.equal(rich.maxInputTokens, 32000);
  assert.equal(rich.maxOutputTokens, 4096);
  assert.deepEqual(rich.inputModalities, ["text", "image"]);
  assert.deepEqual(rich.outputModalities, ["text"]);
  assert.equal(rich.extra.context_length, 32000);
  assert.equal("contextLength" in legacy, false);
  const odd = parseModel({ id: "odd", context_length: "32000", max_output_tokens: -1, architecture: { input_modalities: "text" } });
  assert.deepEqual([odd.contextLength, odd.maxOutputTokens, odd.inputModalities], [undefined, undefined, undefined]);
  assert.equal(odd.extra.context_length, "32000");
  assert.deepEqual((rich.extra.architecture as { input_modalities: string[] }).input_modalities, ["text", "image"]);
  assert.deepEqual(rich.extra.public_metadata, { nested: ["kept"] });
  assert.equal("provider_configuration" in rich.extra, false);
  assert.equal(parseModel({ id: "legacy", input_cost_per_1k: 0 }).pricing?.inputCostPer1k, 0);
  assert.throws(() => parseModel({ id: "x", supported_parameters: "tools" }), ProtocolError);
});

test("model info, rerank, and FIM use Core routes and validate results", async () => {
  const paths: string[] = [];
  const client = new GatewayClient(inferenceConfig(makeFetch(async (url) => {
    paths.push(url.pathname);
    if (url.pathname.endsWith("/model/info")) return Response.json(await fixture("model-info.json"));
    if (url.pathname.endsWith("/rerank")) return Response.json(await fixture("rerank.json"));
    if (url.pathname.endsWith("/fim/completions")) return Response.json(await fixture("fim.json"));
    return Response.json({ error: { code: "not_found" } }, { status: 404 });
  })));
  const info = await client.getModelInfo();
  const ranked = await client.rerank({ model: "cohere/rerank", query: "query", documents: ["first", "second"], topN: 2 });
  const fim = await client.fimCompletion({ model: "mistral/codestral", prompt: "before", suffix: "after" });
  client.close();
  assert.equal(info.data[0]?.modelInfo.supportsFunctionCalling, true);
  assert.equal(info.data[0]?.modelInfo.inputCostPerToken, 0.000001);
  assert.equal(ranked.results[0]?.index, 1);
  assert.equal(fim.choices instanceof Array, true);
  assert.deepEqual(paths, ["/prefix/v1/model/info", "/prefix/v1/rerank", "/prefix/v1/fim/completions"]);
  const malformed = new GatewayClient(inferenceConfig(makeFetch(() => Response.json({ results: [{ index: 0, relevance_score: "bad" }] }))));
  await assert.rejects(malformed.rerank({ model: "cohere/rerank", query: "query", documents: ["doc"] }), ProtocolError);
  malformed.close();
});

test("FIM SSE cancellation closes the response stream without replay", async () => {
  let cancelled = false;
  let calls = 0;
  const fetch = makeFetch((_url, init) => {
    calls += 1;
    const body = new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new TextEncoder().encode('data: {"choices":[{"delta":{"content":"x"}}]}\n\n')); },
      cancel() { cancelled = true; },
    });
    assert.ok(init.signal);
    return new Response(body, { headers: { "content-type": "text/event-stream" } });
  });
  const client = new GatewayClient(inferenceConfig(fetch));
  const controller = new AbortController();
  const stream = client.streamFIMCompletion({ model: "mistral/codestral", prompt: "x" }, { signal: controller.signal });
  assert.equal((await stream.next()).done, false);
  await stream.return(undefined);
  client.close();
  assert.equal(cancelled, true);
  assert.equal(calls, 1);
});

test("concurrent Gateway clients keep credentials isolated and close safely", async () => {
  const seen: string[] = [];
  const fetch = makeFetch((_url, init) => {
    seen.push(new Headers(init.headers).get("authorization") ?? "");
    return Response.json({ object: "list", data: [] });
  });
  const clients = [
    new GatewayClient(new GatewayConfig({ baseURL: "https://gateway.example.test/v1", tokenProvider: () => "token-a", fetch })),
    new GatewayClient(new GatewayConfig({ baseURL: "https://gateway.example.test/v1", tokenProvider: () => "token-b", fetch })),
  ];
  await Promise.all(clients.map((client) => client.listModels()));
  for (const client of clients) client.close();
  assert.deepEqual(seen.sort(), ["Bearer token-a", "Bearer token-b"]);
  await assert.rejects(clients[0]?.listModels(), TransportError);
});

test("unknown models do not fall back and authentication denials do not retry", async () => {
  const paths: string[] = [];
  let calls = 0;
  const retryPolicy = new RetryPolicy({ maxAttempts: 3, baseDelaySeconds: 0, maxDelaySeconds: 0 });
  const fetch = makeFetch((url) => {
    calls += 1;
    paths.push(url.pathname);
    return Response.json({ error: { code: "not_found", message: "synthetic missing model" } }, { status: 404 });
  });
  const client = new GatewayClient(new GatewayConfig({
    baseURL: "https://gateway.example.test/prefix/v1",
    tokenProvider: () => "token",
    retryPolicy,
    fetch,
  }));
  await assert.rejects(client.getModel("openrouter/vendor/missing"), NotFoundError);
  assert.equal(calls, 1);
  assert.deepEqual(paths, ["/prefix/v1/models/openrouter%2Fvendor%2Fmissing"]);
  client.close();

  for (const [status, errorType] of [[401, AuthenticationError], [403, ForbiddenError]] as const) {
    let deniedCalls = 0;
    const denied = new GatewayClient(new GatewayConfig({
      baseURL: "https://gateway.example.test/v1",
      tokenProvider: () => "token",
      retryPolicy,
      fetch: makeFetch(() => {
        deniedCalls += 1;
        return Response.json({ error: { code: "denied" } }, { status });
      }),
    }));
    await assert.rejects(denied.listModels(), errorType);
    assert.equal(deniedCalls, 1);
    denied.close();
  }
});

test("native OpenAI and Anthropic clients use only the configured Gateway origin and dialect", async () => {
  const seen: Array<{ path: string; authorization: string | null; version: string | null }> = [];
  const fetch = makeFetch((url, init) => {
    const headers = new Headers(init.headers);
    seen.push({ path: url.pathname, authorization: headers.get("authorization"), version: headers.get("anthropic-version") });
    if (url.pathname.endsWith("/chat/completions")) {
      return Response.json({ id: "chatcmpl-fixture", object: "chat.completion", created: 1, model: "openrouter/vendor/model", choices: [] });
    }
    if (url.pathname.endsWith("/embeddings")) {
      return Response.json({ object: "list", data: [{ object: "embedding", embedding: [0.1, 0.2], index: 0 }], model: "aidome/embedding-fixture", usage: { prompt_tokens: 1, total_tokens: 1 } });
    }
    if (url.pathname.endsWith("/responses")) return Response.json({ id: "resp_fixture", object: "response", created_at: 1, status: "completed", output: [] });
    return Response.json({ id: "msg_fixture", type: "message", role: "assistant", model: "claude-fixture", content: [], stop_reason: "end_turn", usage: { input_tokens: 1, output_tokens: 1 } });
  });
  const config = inferenceConfig(fetch);
  const openai = createOpenAIClient(config);
  await openai.chat.completions.create({ model: "openrouter/vendor/model", messages: [{ role: "user", content: "fixture" }] });
  const response = await openai.responses.create({ model: "openrouter/vendor/model", input: "fixture" }).asResponse();
  await response.body?.cancel();
  const embedding = await openai.embeddings.create({ model: "aidome/embedding-fixture", input: "fixture" }).asResponse();
  await embedding.body?.cancel();
  const anthropic = createAnthropicClient(config);
  await anthropic.messages.create({ model: "claude-fixture", max_tokens: 2, messages: [{ role: "user", content: "fixture" }] });
  assert.deepEqual(seen.map((call) => call.path), [
    "/prefix/v1/chat/completions",
    "/prefix/v1/responses",
    "/prefix/v1/embeddings",
    "/prefix/v1/messages",
  ]);
  assert.equal(seen[0]?.authorization, "Bearer inference-token");
  assert.equal(seen[3]?.authorization, "Bearer inference-token");
  assert.equal(seen[3]?.version, "2023-06-01");
});

test("official OpenAI keeps Unicode and tool-call payloads in its native response types", async () => {
  let requestBody: Record<string, unknown> | undefined;
  const fetch = makeFetch((_url, init) => {
    requestBody = JSON.parse(String(init.body)) as Record<string, unknown>;
    return Response.json({
      id: "chatcmpl-tool-fixture",
      object: "chat.completion",
      created: 1,
      model: "aidome/workspace-chat",
      choices: [{
        index: 0,
        finish_reason: "tool_calls",
        message: {
          role: "assistant",
          content: "Café ☕",
          tool_calls: [{
            id: "call-fixture",
            type: "function",
            function: { name: "lookup", arguments: '{"query":"café"}' },
          }],
        },
      }],
      usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
    });
  });
  const client = createOpenAIClient(inferenceConfig(fetch));
  const result = await client.chat.completions.create({
    model: "aidome/workspace-chat",
    messages: [{ role: "user", content: "Café, please look this up" }],
    tools: [{
      type: "function",
      function: {
        name: "lookup",
        description: "Look up a fixture",
        parameters: { type: "object", properties: { query: { type: "string" } } },
      },
    }],
  });
  assert.equal(result.choices[0]?.message.content, "Café ☕");
  assert.equal(result.choices[0]?.message.tool_calls?.[0]?.function.arguments, '{"query":"café"}');
  assert.equal((requestBody?.messages as Array<{ content: string }>)[0]?.content, "Café, please look this up");
  assert.equal((requestBody?.tools as Array<{ function: { name: string } }>)[0]?.function.name, "lookup");
});

test("native inference errors retain status and request ID while redacting Gateway body text", async () => {
  const logs: unknown[][] = [];
  const capture = (...args: unknown[]): void => { logs.push(args); };
  const originalConsole = { log: console.log, warn: console.warn, error: console.error };
  console.log = capture as typeof console.log;
  console.warn = capture as typeof console.warn;
  console.error = capture as typeof console.error;
  try {
  const fetch = makeFetch(() => Response.json(
    { error: { code: "policy_blocked", message: "SYNTHETIC_SECRET_BODY" } },
    { status: 403, headers: { "x-request-id": "req-safe-42", "retry-after": "Thu, 01 Jan 1970 00:00:00 GMT" } },
  ));
  const config = inferenceConfig(fetch);
  const openai = createOpenAIClient(config);
  await assert.rejects(openai.models.list(), (error: unknown) => {
    assert.ok(error instanceof Error);
    assert.equal(error.message.includes("SYNTHETIC_SECRET_BODY"), false);
    assert.equal(error.stack?.includes("SYNTHETIC_SECRET_BODY"), false);
    assert.equal("status" in error ? error.status : undefined, 403);
    assert.equal("requestID" in error ? error.requestID : undefined, "req-safe-42");
    assert.equal("headers" in error ? (error.headers as Headers).get("retry-after") : undefined, "Thu, 01 Jan 1970 00:00:00 GMT");
    assert.equal("code" in error ? error.code : undefined, "policy_blocked");
    return true;
  });

  const anthropic = createAnthropicClient(config);
  await assert.rejects(anthropic.messages.create({
    model: "claude-fixture",
    max_tokens: 1,
    messages: [{ role: "user", content: "fixture" }],
  }), (error: unknown) => {
    assert.ok(error instanceof Error);
    assert.equal(error.message.includes("SYNTHETIC_SECRET_BODY"), false);
    assert.equal(error.stack?.includes("SYNTHETIC_SECRET_BODY"), false);
    assert.equal("status" in error ? error.status : undefined, 403);
    assert.equal("requestID" in error ? error.requestID : undefined, "req-safe-42");
    assert.equal("headers" in error ? (error.headers as Headers).get("retry-after") : undefined, "Thu, 01 Jan 1970 00:00:00 GMT");
    return true;
  });
  } finally {
    Object.assign(console, originalConsole);
  }
  assert.deepEqual(logs, []);
});

test("MCP tools and resources preserve server scope and Core's wire shapes", async () => {
  const observed: Array<{ path: string; body: Record<string, unknown>; authorization: string | null }> = [];
  const fetch = makeFetch(async (url, init) => {
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    observed.push({ path: url.pathname, body, authorization: new Headers(init.headers).get("authorization") });
    const method = String(body.method);
    const filename = method === "tools/list" ? "mcp-tools.json"
      : method === "tools/call" ? "mcp-tool-call.json"
        : method === "resources/list" ? "mcp-resources.json" : "mcp-resource-read.json";
    const response = await fixture(filename);
    response.id = body.id;
    return Response.json(response);
  });
  const client = new MCPClient(new MCPConfig({ baseURL: "https://gateway.example.test/prefix", tokenProvider: () => "runtime-token", fetch }));
  const tools = await client.toolsList("gh");
  assert.equal(tools[0]?.title, "Search");
  assert.equal(tools[0]?.outputSchema, undefined);
  assert.deepEqual(tools[0]?.annotations, {
    readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false,
  });
  const called = await client.toolsCall("gh", "search", { query: "fixture" });
  const listed = await client.resourcesList("gh");
  const aggregate = await client.resourcesList();
  const read = await client.resourcesRead("gh", "gh://readme");
  client.close();
  assert.equal(tools[0]?.name, "search");
  assert.equal((called as { isError: boolean }).isError, false);
  assert.equal(listed[0]?.uri, "fixture://readme");
  assert.equal(aggregate[0]?.uri, "fixture://readme");
  assert.equal((read as { contents: Array<{ text: string }> }).contents[0]?.text, "synthetic resource");
  assert.deepEqual(observed.map((call) => call.path), [
    "/prefix/api/gateway/mcp/proxy/gh/",
    "/prefix/api/gateway/mcp/proxy/gh/",
    "/prefix/api/gateway/mcp/proxy/gh/",
    "/prefix/api/gateway/mcp/proxy/",
    "/prefix/api/gateway/mcp/proxy/gh/",
  ]);
  assert.deepEqual(observed[1]?.body.params, { name: "gh__search", arguments: { query: "fixture" } });
  assert.deepEqual(observed[3]?.body.params, {});
  assert.deepEqual(observed[4]?.body.params, { uri: "gh://readme", _server_slug: "gh" });
  assert.ok(observed.every((call) => call.authorization === "Bearer runtime-token"));
});

test("MCP annotation hints reject non-boolean values", async () => {
  const client = new MCPClient(new MCPConfig({
    baseURL: "https://gateway.example.test/prefix",
    tokenProvider: () => "runtime-token",
    fetch: makeFetch((_url, init) => {
      const request = JSON.parse(String(init.body)) as { id: string };
      return Response.json({ jsonrpc: "2.0", id: request.id, result: { tools: [{ name: "gh__search", annotations: { readOnlyHint: "yes" } }] } });
    }),
  }));
  await assert.rejects(client.toolsList("gh"), ProtocolError);
  client.close();
});

test("MCP HTTP 200 JSON-RPC policy and remote errors fail closed", async () => {
  const deniedFetch = makeFetch(async (_url, init) => {
    const request = JSON.parse(String(init.body)) as { id: string };
    const response = await fixture("mcp-policy-denied.json");
    response.id = request.id;
    return Response.json(response);
  });
  const denied = new MCPClient(new MCPConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "runtime", fetch: deniedFetch }));
  await assert.rejects(denied.toolsCall("gh", "blocked"), PolicyDeniedError);
  denied.close();

  const remoteFetch = makeFetch(async (_url, init) => {
    const request = JSON.parse(String(init.body)) as { id: string };
    return Response.json({ jsonrpc: "2.0", id: request.id, error: { code: -32603, message: "upstream secret" } });
  });
  const remote = new MCPClient(new MCPConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "runtime", fetch: remoteFetch }));
  await assert.rejects(remote.toolsCall("gh", "search"), (error: unknown) => error instanceof MCPRemoteError && !error.message.includes("secret"));
  remote.close();

  const ambiguousScope = new MCPClient(new MCPConfig({
    baseURL: "https://gateway.example.test",
    tokenProvider: () => "runtime",
    fetch: makeFetch(async (_url, init) => {
      const request = JSON.parse(String(init.body)) as { id: string };
      return Response.json({ jsonrpc: "2.0", id: request.id, error: { code: -32000, message: "scope required" } });
    }),
  }));
  await assert.rejects(ambiguousScope.toolsCall("gh", "search"), MCPRemoteError);
  ambiguousScope.close();
});

test("MCP validation, ID matching, and administrator credentials remain separate", async () => {
  let calls = 0;
  const badFetch = makeFetch(() => {
    calls += 1;
    return Response.json({ jsonrpc: "2.0", id: "wrong", result: {} });
  });
  const runtimeConfig = new MCPConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "runtime", fetch: badFetch });
  const client = new AsyncMCPClient(runtimeConfig);
  await assert.rejects(client.rpc("prompts/list"), /not enabled/);
  await assert.rejects(client.toolsCall("gh", "bad name"), ValidationError);
  assert.equal(calls, 0);
  await assert.rejects(client.toolsList("gh"), ProtocolError);
  client.close();

  const adminSeen: string[] = [];
  const adminFetch = makeFetch((url, init) => {
    adminSeen.push(`${url.pathname}|${new Headers(init.headers).get("authorization")}`);
    return Response.json([{ slug: "gh", enabled: true }]);
  });
  const admin = new MCPAdminClient(new MCPConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "admin-only", fetch: adminFetch }));
  assert.equal((await admin.listServers())[0]?.slug, "gh");
  admin.close();
  assert.deepEqual(adminSeen, ["/api/gateway/mcp/admin/servers/|Bearer admin-only"]);
});

test("HTTP errors, body bounds, redirects, retries, and POST ambiguity are safe", async () => {
  const errorClient = new GatewayClient(inferenceConfig(makeFetch(() => Response.json(
    { error: { code: "private", message: "secret response" } },
    { status: 403, headers: { "x-request-id": "req-42" } },
  ))));
  await assert.rejects(errorClient.listModels(), (error: unknown) => error instanceof Error && !error.message.includes("secret response") && "requestId" in error && error.requestId === "req-42");
  errorClient.close();

  const policyDenied = new GatewayClient(inferenceConfig(makeFetch(() => Response.json(
    { error: { code: "policy_blocked", message: "synthetic secret" } },
    { status: 403 },
  ))));
  await assert.rejects(policyDenied.listModels(), (error: unknown) => error instanceof PolicyDeniedError && !error.message.includes("synthetic secret"));
  policyDenied.close();

  const redirect = new GatewayClient(inferenceConfig(makeFetch(() => new Response(null, { status: 302, headers: { location: "https://outside.example/" } }))));
  await assert.rejects(redirect.listModels(), UnexpectedRedirectError);
  redirect.close();

  const tooLarge = new GatewayClient(inferenceConfig(makeFetch(() => new Response('{"object":"list","data":[]}', { headers: { "content-type": "application/json" } })), { maxResponseBytes: 8 }));
  await assert.rejects(tooLarge.listModels(), ProtocolError);
  tooLarge.close();

  let attempts = 0;
  const retryConfig = inferenceConfig(makeFetch(() => {
    attempts += 1;
    return attempts === 1 ? Response.json({ error: { code: "busy" } }, { status: 503 }) : Response.json({ object: "list", data: [] });
  }), { retryPolicy: new RetryPolicy({ maxAttempts: 2, baseDelaySeconds: 0, maxDelaySeconds: 0 }) });
  const retry = new GatewayClient(retryConfig);
  assert.deepEqual((await retry.listModels()).data, []);
  retry.close();
  assert.equal(attempts, 2);

  const timeoutFetch: typeof fetch = async (_input, init) => new Promise((_resolve, reject) => {
    init?.signal?.addEventListener("abort", () => reject(new DOMException("timeout details", "AbortError")), { once: true });
  });
  const mcp = new MCPClient(new MCPConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "runtime", timeoutMs: 5, fetch: timeoutFetch }));
  await assert.rejects(mcp.toolsCall("gh", "write"), (error: unknown) => error instanceof IndeterminateOutcomeError && error.indeterminate && !error.message.includes("details"));
  mcp.close();
});

test("official OpenAI streaming consumes split SSE data and exposes final AIdome metadata", async () => {
  const firstEvent = 'data: {"id":"chunk-1","choices":[{"index":0,"delta":{"content":"café"},"finish_reason":null}]}\n\n';
  const finalEvent = 'data: {"id":"chunk-2","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"aidome":{"reasoning":{"requested":"high","applied":"medium","clamped":true}}}\n\n';
  const encoder = new TextEncoder();
  const firstBytes = encoder.encode(firstEvent);
  const splitAt = firstBytes.indexOf(0xc3) + 1;
  let releaseFinal: (() => void) | undefined;
  const finalGate = new Promise<void>((resolveFinal) => { releaseFinal = resolveFinal; });
  let finalSent = false;
  const fetch = makeFetch(() => new Response(new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(firstBytes.slice(0, splitAt));
      controller.enqueue(firstBytes.slice(splitAt));
    },
    async pull(controller) {
      await finalGate;
      if (finalSent) return;
      finalSent = true;
      controller.enqueue(encoder.encode(finalEvent));
      controller.enqueue(encoder.encode("data: [DONE]\n\n"));
      controller.close();
    },
  }), { headers: { "content-type": "text/event-stream" } }));
  const client = createOpenAIClient(inferenceConfig(fetch));
  const stream = await client.chat.completions.create({
    model: "aidome/workspace-chat",
    messages: [{ role: "user", content: "fixture" }],
    stream: true,
  });
  const iterator = stream[Symbol.asyncIterator]();
  const first = await iterator.next();
  assert.equal(first.value?.choices[0]?.delta.content, "café");
  assert.equal(finalSent, false);
  releaseFinal?.();
  const chunks: unknown[] = [first.value];
  while (true) {
    const next = await iterator.next();
    if (next.done) break;
    chunks.push(next.value);
  }
  const metadata = extractStreamMetadata(chunks.at(-1));
  assert.deepEqual(metadata.reasoning, { requested: "high", applied: "medium", clamped: true });
});

test("native OpenAI stream cancellation closes the response body", async () => {
  let canceled = false;
  const encoder = new TextEncoder();
  const fetch = makeFetch(() => new Response(new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode('data: {"id":"chunk-1","choices":[{"index":0,"delta":{"content":"first"},"finish_reason":null}]}\n\n'));
    },
    pull() {
      return new Promise<void>(() => undefined);
    },
    cancel() {
      canceled = true;
    },
  }), { headers: { "content-type": "text/event-stream" } }));
  const client = createOpenAIClient(inferenceConfig(fetch));
  const stream = await client.chat.completions.create({
    model: "aidome/workspace-chat",
    messages: [{ role: "user", content: "fixture" }],
    stream: true,
  });
  const iterator = stream[Symbol.asyncIterator]();
  const first = await iterator.next();
  assert.equal(first.value?.choices[0]?.delta.content, "first");
  stream.controller.abort();
  await iterator.return?.();
  assert.equal(canceled, true);
});

test("invalid credentials fail before fetch and are not included in error text", async () => {
  let calls = 0;
  const client = new GatewayClient(new GatewayConfig({
    baseURL: "https://gateway.example.test/v1",
    tokenProvider: () => " secret ",
    fetch: makeFetch(() => { calls += 1; return Response.json({ object: "list", data: [] }); }),
  }));
  await assert.rejects(client.listModels(), (error: unknown) => error instanceof AuthenticationError && !error.message.includes("secret"));
  client.close();
  assert.equal(calls, 0);
});

test("explicit MCP cancellation aborts one in-flight POST and releases the client", async () => {
  let calls = 0;
  let markStarted: (() => void) | undefined;
  const started = new Promise<void>((resolveStarted) => { markStarted = resolveStarted; });
  const fetch: typeof globalThis.fetch = async (_input, init) => {
    calls += 1;
    markStarted?.();
    return new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), { once: true });
    });
  };
  const client = new MCPClient(new MCPConfig({
    baseURL: "https://gateway.example.test",
    tokenProvider: () => "runtime",
    fetch,
  }));
  const controller = new AbortController();
  const pending = client.toolsCall("gh", "write", {}, { signal: controller.signal });
  await started;
  controller.abort(new DOMException("synthetic cancellation", "AbortError"));
  await assert.rejects(pending, /synthetic cancellation/);
  assert.equal(calls, 1);
  client.close();
  await assert.rejects(client.toolsList("gh"), TransportError);
});

test("native clients refresh the token per request and resolve it exactly once per request", async () => {
  const seen: string[] = [];
  let current = "t1";
  let resolutions = 0;
  const provider = (): string => {
    resolutions += 1;
    return current;
  };
  const anthropicFetch = makeFetch((_url, init) => {
    seen.push(new Headers(init.headers).get("authorization") ?? "");
    return Response.json({ id: "msg_fixture", type: "message", role: "assistant", model: "claude-fixture", content: [], stop_reason: "end_turn", usage: { input_tokens: 1, output_tokens: 1 } });
  });
  const anthropic = createAnthropicClient(new GatewayConfig({ baseURL: "https://gateway.example.test/v1", tokenProvider: provider, fetch: anthropicFetch }));
  await anthropic.messages.create({ model: "claude-fixture", max_tokens: 2, messages: [{ role: "user", content: "fixture" }] });
  assert.deepEqual(seen, ["Bearer t1"]);
  current = "t2";
  await anthropic.messages.create({ model: "claude-fixture", max_tokens: 2, messages: [{ role: "user", content: "fixture" }] });
  assert.deepEqual(seen, ["Bearer t1", "Bearer t2"]);
  assert.equal(resolutions, 3); // one bootstrap snapshot + one per request

  const before = resolutions;
  const gateway = new GatewayClient(new GatewayConfig({
    baseURL: "https://gateway.example.test/v1",
    tokenProvider: provider,
    fetch: makeFetch(() => Response.json({ object: "list", data: [] })),
  }));
  await gateway.listModels();
  gateway.close();
  assert.equal(resolutions, before + 1); // direct transport resolves once per request
});
