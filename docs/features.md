# Feature and route boundaries

Checked against the AIdome Core main branch of 2026-12-20 (after Core v3.26.0). A mounted route proves routing source only, not provider/profile or live parity.

| Core route group | SDK support | Evidence |
|---|---|---|
| `/v1/models`, `/v1/models/{model_id}`, `/v1/model/info` | Typed list/retrieve, optional limits, input/output types, pricing and supported parameters, LiteLLM model info and per-token costs | Source + synthetic fixture |
| `/v1/chat/completions`, `/v1/responses`, `/v1/embeddings` | Official OpenAI SDK interfaces; SDK retries disabled | Source + synthetic native-client tests |
| `/v1/messages` | Official Anthropic Messages client | Source + synthetic native-client tests |
| `/v1/rerank`, `/v1/fim/completions` | Narrow typed methods; FIM SSE and cancellation supported | Source + synthetic fixtures |
| `/v1/completions`, `/v1/messages/count_tokens`, `/v1/files`, `/v1/uploads`, `/v1/batches`, `/v1/messages/batches`, image/audio routes, Responses retrieve/delete/input-items/cancel/tool-output, videos | Route is mounted; not a dedicated SDK helper | Source only / partial |
| `/api/gateway/mcp/proxy/` | Stateless tools/resources JSON-RPC facade and typed annotations | Source + synthetic fixtures |
| MCP Streamable HTTP sessions | Not supported by current Core transport contract | Blocked: no session header, GET SSE, DELETE or negotiated protocol |
| MCP admin/configuration, monitoring, health, governance and tool-control routes | Existing read-only MCP server list only; other admin functions are not SDK helpers | Source only / partial |

No local policy engine, provider fallback, hidden telemetry, or other AIdome product dependency is introduced. Native provider client types own their request/response behavior. Streaming and cancellation use the official provider clients where those routes exist.
