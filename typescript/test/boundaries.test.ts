import assert from "node:assert/strict";
import test from "node:test";
import {
  GatewayClient,
  GatewayConfig,
  GatewayError,
  MCPClient,
  MCPConfig,
  RetryPolicy,
  createOpenAIClient,
  type GatewayConfigOptions,
} from "../src/index.js";
import { JSONTransport } from "../src/transport.js";

const TARGET = "https://gateway.example.test/resource";
const JSON_TYPE = { "content-type": "application/json" };
const SSE_TYPE = { "content-type": "text/event-stream" };
const TOO_LARGE = { name: "ProtocolError", message: "Gateway response exceeded the configured size limit", code: "response_too_large" };
const bytes = (text: string): Uint8Array => new TextEncoder().encode(text);
const invalidUTF8 = (before: string, after: string): Uint8Array => new Uint8Array([...bytes(before), 0xff, ...bytes(after)]);

function baseURL(value: string, options: Partial<GatewayConfigOptions> = {}): string {
  return new GatewayConfig({ baseURL: value, tokenProvider: () => "fixture-token", ...options }).baseURL;
}

function transport(handler: (init: RequestInit) => Response, options: Partial<GatewayConfigOptions> = {}): JSONTransport {
  const fetch: typeof globalThis.fetch = async (_input, init = {}) => handler(init);
  return new JSONTransport(new MCPConfig({ baseURL: "https://gateway.example.test", tokenProvider: () => "fixture-token", fetch, ...options }));
}

const reply = (content: Uint8Array | string, status = 200, headers: Record<string, string> = JSON_TYPE): Promise<unknown> =>
  transport(() => new Response(typeof content === "string" ? content : Buffer.from(content), { status, headers })).request("GET", TARGET);

/** A response body that records how many bytes were read and whether it was cancelled. */
function chunks(...parts: Uint8Array[]): { body: ReadableStream<Uint8Array>; read: () => number; cancelled: () => boolean } {
  let index = 0;
  let read = 0;
  let cancelled = false;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      const part = parts[index];
      index += 1;
      if (part === undefined) return controller.close();
      read += part.byteLength;
      controller.enqueue(part);
    },
    cancel() { cancelled = true; },
  }, { highWaterMark: 0 });
  return { body, read: () => read, cancelled: () => cancelled };
}

async function collect(events: AsyncIterable<unknown>): Promise<unknown[]> {
  const result: unknown[] = [];
  for await (const event of events) result.push(event);
  return result;
}

test("accepted base URLs", () => {
  for (const [value, expected] of [
    ["  https://gateway.example.test/v1 \r\n", "https://gateway.example.test/v1"],
    ["HTTPS://Gateway.Example.Test:443/v1", "https://gateway.example.test/v1"],
    ["https://gateway.example.test:8443/a/v1//", "https://gateway.example.test:8443/a/v1"],
    ["https://gateway.example.test//v1", "https://gateway.example.test//v1"],
    ["https://gateway.example.test/a b/v1", "https://gateway.example.test/a%20b/v1"],
    ["https://gateway.example.test/é/v1", "https://gateway.example.test/%C3%A9/v1"],
    ["https://gateway.example.test/%C3%A9/v1", "https://gateway.example.test/%C3%A9/v1"],
    ["https://gateway.example.test/a%2Fb/v1", "https://gateway.example.test/a%2Fb/v1"],
    ["https://gateway.example.test/a%25b/v1", "https://gateway.example.test/a%25b/v1"],
    ["https://gateway.example.test/a%25zz/v1", "https://gateway.example.test/a%25zz/v1"],
    ["https://gateway.example.test/a%252Fb/v1", "https://gateway.example.test/a%252Fb/v1"],
    [`https://${"a".repeat(63)}.test/v1`, `https://${"a".repeat(63)}.test/v1`],
    ["https://gateway.example.test./v1", "https://gateway.example.test./v1"],
    ["https://my_gateway.example.test/v1", "https://my_gateway.example.test/v1"],
    ["https://bücher.example.test/v1", "https://xn--bcher-kva.example.test/v1"],
    ["https://[2001:db8::1]:8443/v1", "https://[2001:db8::1]:8443/v1"],
  ] as const) assert.equal(baseURL(value), expected, JSON.stringify(value));
});

test("ambiguous base URLs are refused instead of repaired", () => {
  const backslash = "Gateway base URL must not contain backslashes";
  const control = "Gateway base URL must not contain control characters";
  const traversal = "Gateway base URL path must not contain traversal segments";
  const absolute = "Gateway base URL must be an absolute HTTP(S) URL";
  const credentials = "Gateway base URL must not include credentials";
  const invalid = "Gateway base URL is invalid";
  for (const [value, message] of [
    ["https://gateway.example.test/a\\b/v1", backslash],
    ["https://gateway.example.test/a\\..\\v1", backslash],
    ["https://gateway.example.test\\@other.example.test/v1", backslash],
    ["https://gateway.example.test/a%5Cb/v1", backslash],
    ["https://gateway.example.test/a%255cb/v1", backslash],
    ["https://gateway.exa\tmple.test/v1", control],
    ["https://gateway.example.test/a\nb/v1", control],
    ["https://gateway.example.test/a\0b/v1", control],
    ["https://gateway.example.test/a\x7fb/v1", control],
    ["\x1fhttps://gateway.example.test/v1", control],
    ["https://gateway.example.test/%252e%252e/v1", traversal],
    ["https://gateway.example.test/%25252e%2525252e/v1", traversal],
    ["https://gateway.example.test/a%252F%2e.%252Fb/v1", traversal],
    ["https://gateway.example.test/%25zz%252F%252e%252e/v1", traversal],
    ["https:gateway.example.test/v1", absolute],
    ["https:/gateway.example.test/v1", absolute],
    ["https:///gateway.example.test/v1", absolute],
    ["https://@gateway.example.test/v1", credentials],
    ["https://:@gateway.example.test/v1", credentials],
    ["https://a..b/v1", invalid],
    ["https://.a.test/v1", invalid],
    ["https://a.test../v1", invalid],
    [`https://${"a".repeat(64)}.test/v1`, invalid],
  ] as const) assert.throws(() => baseURL(value), { name: "ValidationError", message }, JSON.stringify(value));
});

test("an empty query or fragment is dropped, so requests keep their path", async () => {
  for (const suffix of ["?", "#", "?#"]) {
    const seen: string[] = [];
    const client = new GatewayClient(new GatewayConfig({
      baseURL: `https://gateway.example.test/v1${suffix}`,
      tokenProvider: () => "fixture-token",
      fetch: async (input) => {
        seen.push(input instanceof Request ? input.url : input.toString());
        return Response.json({ object: "list", data: [] });
      },
    }));
    await client.listModels();
    assert.deepEqual(seen, ["https://gateway.example.test/v1/models"]);
  }
});

test("rejected base URLs", () => {
  const absolute = "Gateway base URL must be an absolute HTTP(S) URL";
  const query = "Gateway base URL must not include a query or fragment";
  const traversal = "Gateway base URL path must not contain traversal segments";
  const encoding = "Gateway base URL path encoding is invalid";
  for (const [value, message] of [
    ["", "A Gateway base URL is required"],
    [" \n", "A Gateway base URL is required"],
    ["https://[::1/v1", "Gateway base URL is invalid"],
    ["https://gateway.example.test:99999/v1", "Gateway base URL is invalid"],
    ["gateway.example.test/v1", "Gateway base URL is invalid"],
    ["ftp://gateway.example.test/v1", absolute],
    ["https://user@gateway.example.test/v1", "Gateway base URL must not include credentials"],
    ["https://gateway.example.test/v1?a=b", query],
    ["https://gateway.example.test/v1#a", query],
    ["http://gateway.example.test/v1", "HTTP is permitted only for explicitly enabled loopback fixtures"],
    ["https://gateway.example.test/../v1", traversal],
    ["https://gateway.example.test/%2e%2e/v1", traversal],
    ["https://gateway.example.test/a%2F..%2Fb/v1", traversal],
    ["https://gateway.example.test/a%zz/v1", encoding],
    ["https://gateway.example.test/%ff/v1", encoding],
    ["https://gateway.example.test/v1/v1", "Inference base URL must contain exactly one /v1 suffix"],
    ["https://gateway.example.test/v2", "Inference base URL must end in /v1"],
  ] as const) assert.throws(() => baseURL(value), { name: "ValidationError", message }, JSON.stringify(value));
});

test("loopback HTTP needs the explicit option and covers only loopback hosts", () => {
  for (const host of ["localhost", "127.0.0.1", "[::1]"]) {
    const value = `http://${host}:8080/v1`;
    assert.equal(baseURL(value, { allowInsecureLoopback: true }), value);
    assert.throws(() => baseURL(value), { name: "ValidationError" });
  }
  for (const host of ["127.0.0.2", "x.localhost", "gateway.example.test"]) {
    assert.throws(() => baseURL(`http://${host}/v1`, { allowInsecureLoopback: true }), { name: "ValidationError" });
  }
});

test("lenient and deeply nested JSON is decoded", async () => {
  for (const [content, expected] of [
    ['{"a":1,"a":2}', { a: 2 }],
    ["[1e999]", [Infinity]],
    ["\uFEFF{}", {}],
    ['"é"', "é"],
    ["null", null],
  ] as const) assert.deepEqual(await reply(content), expected);
  let nested = await reply("[".repeat(200) + "]".repeat(200));
  for (let depth = 1; depth < 200; depth += 1) nested = (nested as unknown[])[0];
  assert.deepEqual(nested, []);
});

test("unreadable successful responses fail with a protocol error", async () => {
  for (const content of ["{", "{} x", invalidUTF8('"', '"')]) {
    await assert.rejects(reply(content), { name: "ProtocolError", message: "Gateway returned malformed JSON", code: "malformed_json" });
  }
  for (const content of ["", "\uFEFF"]) await assert.rejects(reply(content), { name: "ProtocolError", code: "empty_response" });
  for (const type of ["text/html", "application/jsonp"]) {
    await assert.rejects(reply("{}", 200, { "content-type": type }), { name: "ProtocolError", code: "unexpected_content_type" });
  }
});

test("the response size limit is inclusive and is checked while reading", async () => {
  const options = { maxResponseBytes: 10 };
  const ones = (size: number): Uint8Array[] => Array.from({ length: size }, () => bytes("1"));
  const respond = (size: number, status = 200): Promise<unknown> =>
    transport(() => new Response(chunks(...ones(size)).body, { status, headers: JSON_TYPE }), options).request("GET", TARGET);
  assert.equal(await respond(10), 1111111111);
  await assert.rejects(respond(11), TOO_LARGE);
  await assert.rejects(respond(10, 500), { name: "ServerError" });
  await assert.rejects(respond(11, 500), TOO_LARGE);

  const declared = chunks(bytes("1".repeat(11)));
  await assert.rejects(
    transport(() => new Response(declared.body, { headers: { ...JSON_TYPE, "content-length": "11" } }), options).request("GET", TARGET),
    TOO_LARGE,
  );
  assert.deepEqual([declared.read(), declared.cancelled()], [0, true]);

  const long = chunks(...ones(100));
  await assert.rejects(transport(() => new Response(long.body, { headers: JSON_TYPE }), options).request("GET", TARGET), TOO_LARGE);
  assert.ok(long.read() < 20);
  assert.equal(long.cancelled(), true);
});

test("stream events survive any chunking and stop at the end marker", async () => {
  const text = ': note\r\nevent: x\r\ndata: {"a":\r\ndata: "é"}\r\n\r\ndata:2\n\ndata: [DONE]\n\ndata: 3\n\n';
  const source = chunks(...[...bytes(text)].map((value) => new Uint8Array([value])));
  const client = transport(() => new Response(source.body, { headers: SSE_TYPE }));
  assert.deepEqual(await collect(client.streamJSON(TARGET, {})), [{ a: "é" }, 2]);
  assert.equal(source.cancelled(), true);
});

test("the stream limit covers the whole stream, including an unfinished line", async () => {
  for (const part of ["data: 1\n\n", "x".repeat(9)]) {
    const source = chunks(...Array.from({ length: 20 }, () => bytes(part)));
    const client = transport(() => new Response(source.body, { headers: SSE_TYPE }), { maxResponseBytes: 50 });
    await assert.rejects(collect(client.streamJSON(TARGET, {})), TOO_LARGE);
    assert.ok(source.read() < 100);
    assert.equal(source.cancelled(), true);
  }
});

test("stream errors are typed", async () => {
  for (const [content, status, headers, expected] of [
    ["data: {\n\n", 200, SSE_TYPE, { name: "ProtocolError", code: "malformed_json" }],
    ["data: 1", 200, SSE_TYPE, { name: "ProtocolError", code: "malformed_sse" }],
    ["{}", 200, JSON_TYPE, { name: "ProtocolError", code: "unexpected_content_type" }],
    ["{", 503, JSON_TYPE, { name: "ServerError", code: undefined }],
  ] as const) {
    const client = transport(() => new Response(content, { status, headers }));
    await assert.rejects(collect(client.streamJSON(TARGET, {})), expected);
  }
});

test("error responses keep their status and code and drop their text", async () => {
  for (const content of ["{", "", "[]", '{"error":"fixture-secret"}', invalidUTF8("", "")]) {
    await assert.rejects(reply(content, 403), { name: "ForbiddenError", message: "Gateway authorization denied the request", code: undefined });
  }
  const blocked = invalidUTF8('{"error":{"code":"policy_blocked","message":"fixture-secret', '"}}');
  await assert.rejects(reply(blocked, 403, { ...JSON_TYPE, "x-request-id": "req-1" }), (error: unknown) => {
    assert.ok(error instanceof GatewayError);
    assert.deepEqual([error.name, error.code, error.requestId], ["PolicyDeniedError", "policy_blocked", "req-1"]);
    assert.ok(!`${error.message} ${JSON.stringify(error)}`.includes("fixture-secret"));
    return true;
  });
});

test("only GET is retried, only when enabled, and only for transient failures", async () => {
  const retryPolicy = new RetryPolicy({ maxAttempts: 3, baseDelaySeconds: 0, maxDelaySeconds: 0 });
  const run = async (method: "GET" | "POST", failure: number | "network", options: Partial<GatewayConfigOptions>): Promise<[number, unknown]> => {
    let calls = 0;
    const client = transport(() => {
      calls += 1;
      if (failure === "network") throw new TypeError("fixture-secret");
      return new Response(failure === 200 ? "{" : "{}", { status: failure, headers: JSON_TYPE });
    }, options);
    const error: unknown = await client.request(method, TARGET).then(() => undefined, (reason: unknown) => reason);
    assert.ok(error instanceof GatewayError);
    assert.ok(!error.message.includes("fixture-secret"));
    return [calls, error.name];
  };
  for (const [failure, name, attempts] of [
    [429, "RateLimitError", 3], [500, "ServerError", 3], [502, "ServerError", 3], [503, "ServerError", 3], [504, "ServerError", 3],
    [501, "ServerError", 1], [403, "ForbiddenError", 1], [200, "ProtocolError", 1], ["network", "TransportError", 3],
  ] as const) {
    assert.deepEqual(await run("GET", failure, { retryPolicy }), [attempts, name]);
    assert.deepEqual(await run("GET", failure, {}), [1, name]);
  }
  assert.deepEqual(await run("POST", 503, { retryPolicy }), [1, "ServerError"]);
  assert.deepEqual(await run("POST", "network", { retryPolicy }), [1, "IndeterminateOutcomeError"]);

  let toolCalls = 0;
  const mcp = new MCPClient(new MCPConfig({
    baseURL: "https://gateway.example.test",
    tokenProvider: () => "fixture-token",
    retryPolicy,
    fetch: async () => { toolCalls += 1; throw new TypeError("fixture-secret"); },
  }));
  await assert.rejects(mcp.toolsCall("server", "tool", {}), { name: "IndeterminateOutcomeError" });
  assert.equal(toolCalls, 1);
});

test("a base URL prefix with an encoded slash reaches the native client unchanged", async () => {
  const seen: string[] = [];
  const client = createOpenAIClient(new GatewayConfig({
    baseURL: "https://gateway.example.test/a%2Fb/v1",
    tokenProvider: () => "fixture-token",
    fetch: async (input) => {
      seen.push(input instanceof Request ? input.url : input.toString());
      return Response.json({ object: "list", data: [] });
    },
  }));
  await client.models.list();
  assert.deepEqual(seen, ["https://gateway.example.test/a%2Fb/v1/models"]);
});
