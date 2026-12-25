# Compatibility and qualification

Checked against the AIdome Core main branch of 2026-12-20 (after Core v3.26.0). Fixtures are synthetic. No authorized nonproduction Gateway was available, so nothing is `LIVE_QUALIFIED`.

| Capability | Source state | Fixture state | Live state | Evidence/limit |
|---|---|---|---|---|
| `GET /v1/models`, `GET /v1/models/{model_id}` | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | Old OpenAI envelope and nested public metadata both parse; IDs remain unchanged. |
| Model list `supported_parameters` and OpenRouter-style per-token `pricing`; LiteLLM `/v1/model/info` capability/cost data | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | Pricing is omitted when unknown or exposure is disabled; per-token decimal strings remain exact. |
| Model list limits (`context_length`, `max_input_tokens`, `max_output_tokens`) and `architecture` input/output types | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | A field is absent when Core does not know the value; the SDKs leave it unset. |
| Model type and embedding dimensions | `NOT_SUPPORTED` | `NOT_SUPPORTED` | `BLOCKED` | Not included in Core's current public metadata allowlist; no local capability is inferred. |
| OpenAI chat, Responses, embeddings | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | Official SDK interfaces retained; provider/profile parity not established. |
| Anthropic Messages | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | Native Anthropic client, Bearer auth and version header covered. |
| `/v1/rerank`, `/v1/fim/completions` | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | Narrow typed methods; live provider/self-hosted profile behavior remains unqualified. FIM SSE is parsed and cancellation closes the response. |
| `/v1/model/info` | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | LiteLLM-shaped model rows; allowlisted capabilities and per-token cost fields only. |
| MCP tools/resources JSON-RPC proxy | `SOURCE_VERIFIED` | `FIXTURE_TESTED` | `BLOCKED` | Only Core exposed methods are supported; annotations are descriptive hints, not policy. |
| MCP full Streamable HTTP session lifecycle | `PARTIAL` | `PARTIAL` | `BLOCKED` | Core `MCPGatewayProxyView` accepts JSON-RPC POSTs, returns fixed protocol `2024-11-05`, and returns no session ID/header. No session isolation, GET SSE stream, DELETE termination, or version negotiation is implemented there. |
| Core files/uploads/batches, images/audio, completions, Messages token count, Responses store/background/tool outputs, videos | `SOURCE_VERIFIED` | `PARTIAL` | `BLOCKED` | Routes are mounted; native provider/feature parity is not claimed. |
| Core MCP admin, sessions, monitoring, tool-control, health, trusted issuer endpoints | `SOURCE_VERIFIED` | `PARTIAL` | `BLOCKED` | Administrative/configuration surfaces are outside the first-party data-plane helpers except read-only MCP server listing. |
| Realtime WebSocket and server-only/internal APIs | `SOURCE_VERIFIED` | `NOT_SUPPORTED` | `BLOCKED` | Not exposed by this SDK. |

Core's MCP endpoint supports `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`, `resources/list`, and `resources/read` in the proxy view. It does not demonstrate the lifecycle required by the official MCP session transports. A session-capable SDK client cannot be qualified without compatible Core implementation. The SDK does not connect directly to registered upstream servers.

Live tests must be opt-in, use an authorized nonproduction deployment and synthetic inputs, and record Core version, model ID/profile, tenant role/scope, exact command, and result. Never run a real side-effecting MCP tool.
