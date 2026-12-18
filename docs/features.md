# Feature and route boundaries

This SDK intentionally wraps only the source-confirmed surface below. A mounted route is not evidence that every model, provider, profile, modality, or deployment supports it.

| Surface | Client path | What is covered here |
|---|---|---|
| Model metadata | `GET /v1/models`, `GET /v1/models/{model_id}` | Typed exact IDs; nested slashes encoded as one segment |
| OpenAI dialect | Official client at configured `/v1` | Chat, Responses, and embeddings calls can be made through the official client; profile parity is not claimed |
| Anthropic dialect | Official client at configured Gateway root | Messages with Bearer auth and `anthropic-version`; other Anthropic operations are not certified |
| AIdome metadata | `extract_gateway_metadata`, `extract_stream_metadata` | Optional reasoning requested/applied/clamped and request ID extraction; never a policy decision |
| MCP | Core proxy JSON-RPC allowlist | Tools/resources list and explicit call/read; see [MCP limitations](mcp.md) |

Files, batches, media, completions, videos, prompts, decisions, reranking, and vector stores do not have added first-party helpers in this version. The underlying official clients may expose methods, but this SDK has not qualified their behavior through Core. Decision, rerank, and governed vector-store operations stay unsupported until their source contracts and prerequisites are verified.

The official native clients own response types, SSE decoding, tool-call serialization, cancellation, and stream iteration. The SDK does not buffer a stream or modify provider responses. Inspect each streamed event with `extract_stream_metadata` / `extractStreamMetadata` if desired; keep consuming the native stream and inspect the final event for final metadata.
