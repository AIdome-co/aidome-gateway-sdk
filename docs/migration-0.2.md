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
