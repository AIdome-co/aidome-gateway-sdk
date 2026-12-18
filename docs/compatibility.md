# Compatibility and qualification

The local fixture suite validates request construction, safety properties, and response parsing. It does not validate a licensed Gateway deployment, provider account, model profile, MCP tenant, or real upstream server.

| Operation | Source | Local fixture | Licensed deployment |
|---|---|---|---|
| Models list/retrieve | Confirmed | Implemented | Not run; blocked by absence of an authorized test instance |
| OpenAI chat, Responses, embeddings routes | Mounted in Core | Native wire tests / synthetic requests | Provider/profile and modality behavior not qualified |
| Anthropic Messages | Confirmed | Native wire test including Bearer/version headers | Not run; blocked |
| MCP list/call/read | Confirmed route and scopes | Synthetic JSON-RPC tests including denial | Tenant and live scope tests not run; blocked |
| MCP Streamable HTTP | Core handshake/version/session confirmed | Not implemented as an SDK transport | Interoperability not qualified |
| Files, media, completions, videos | Routes mounted | No helper/feature parity claim | Blocked |
| Decision, rerank, vector stores | No reviewed dedicated route/prerequisites incomplete | Unsupported | Blocked |

Live tests must be opt-in, use an authorized nonproduction deployment and synthetic inputs, and record Core version, model ID/profile, tenant role/scope, exact command, and result. Never run a real side-effecting MCP tool. Broader roadmap prerequisites remain outside this repository's local proof; the private engineering ledger records their current state.
