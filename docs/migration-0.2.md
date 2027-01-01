# Migration to 0.2.0-dev

This candidate keeps the native OpenAI and Anthropic clients and the existing MCP JSON-RPC facade. `GatewayClient` / `AsyncGatewayClient` and the TypeScript `GatewayClient` now also expose rerank, FIM, FIM streaming, and model-info operations.

```python
catalog = gateway.model_info()
assert catalog.data[0].model_info.supports_function_calling is not None
ranked = gateway.rerank("cohere/rerank", "query", ["a", "b"], top_n=2)
events = gateway.stream_fim_completion("mistral/codestral", "before", suffix="after")
try:
    for event in events:
        print(event)
finally:
    events.close()
```

```ts
const catalog = await gateway.getModelInfo();
const ranked = await gateway.rerank({ model: "cohere/rerank", query: "query", documents: ["a", "b"], topN: 2 });
const stream = gateway.streamFIMCompletion({ model: "mistral/codestral", prompt: "before", suffix: "after" });
try {
  for await (const event of stream) console.log(event);
} finally {
  await stream.return(undefined);
}
```

Model `pricing` uses exact decimal strings per token when Core returns it. Missing pricing means unknown/unexposed; a string `"0"` is an explicit zero. `supported_parameters` is optional. `/v1/model/info` exposes allowlisted capability booleans and numeric costs. Model type and embedding dimensions are not present in the current public allowlist and are not inferred.

MCP `MCPTool` adds `title` and `annotations`. Existing `name`, `server_slug`/`serverSlug`, `description`, `input_schema`/`inputSchema`, and `extra` remain. The parser accepts `output_schema`/`outputSchema` if Core later exposes one; current Core drops upstream output schemas and annotation titles. Annotation values are untrusted descriptive hints. No session-capable MCP class is included because current Core does not implement its required lifecycle.

## Stricter base URLs

Some base URLs were accepted although a proxy, the HTTP library, and the SDK could read them differently. Creating a config with one of them now raises `ValidationError` before any request is sent. An ordinary `https://host/optional-prefix/v1` URL is not affected.

| Base URL contains | Before | What to do |
|---|---|---|
| A backslash, or `%5C` | Python kept it; TypeScript turned `\` into `/` | Use `/` |
| A tab, newline, or other control character inside the URL | Removed, encoded, or kept | Remove it. Surrounding whitespace, such as a final newline from a file, is still trimmed |
| `.` or `..` path segments encoded more than once, such as `%252e%252e` | Kept | Write the final path |
| An incomplete escape such as `%zz`, or an escape that is not UTF-8 such as `%ff` | Python kept it; TypeScript already refused it | Encode the character correctly, for example `%25` for a percent sign |
| An empty host label such as `a..b`, one longer than 63 characters, or (Python) a character that a domain name cannot contain | Kept | Correct the host name |
| `https:host`, `https:/host`, or `https:///host` | TypeScript repaired it; Python already refused it | Write `https://host` |
| An empty user name, `https://@host` | TypeScript dropped it; Python already refused it | Remove the `@` |

An encoded slash (`%2F`) or percent sign (`%25`) in a deployment prefix still works.

## Unreadable JSON responses

A successful response that cannot be read always raises `ProtocolError` with the code `malformed_json`:

- **TypeScript:** a body that is not valid UTF-8. Invalid bytes were replaced before, so a changed value could reach the caller. Python already refused it.
- **Python:** extremely deep nesting, or an integer with thousands of digits. These raised `RecursionError` or `ValueError` before.

Error responses are still read leniently. An unreadable error body does not hide the HTTP status, the typed error, or a readable error code. Events in a stream and bodies read by the official OpenAI and Anthropic clients are decoded as before.

## Size limits and empty URL suffixes

- **Python:** `stream_json` and the streaming methods built on it now count bytes as they arrive. Before, a line that never ended was buffered past `max_response_bytes`. The limit counts the bytes received, as in TypeScript, so both characters of a `\r\n` line ending count.
- **TypeScript:** an empty `?` or `#` at the end of `baseURL` is dropped, as in Python. Before, it stayed in the URL and requests went to addresses such as `/v1?/models`.
