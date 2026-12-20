# MCP runtime and administrator access

`MCPClient` / `AsyncMCPClient` preserve the existing stateless JSON-RPC facade. They call Core's proxy for `tools/list`, `tools/call`, `resources/list`, and `resources/read`; call/read operations require an explicit configured server slug. No SDK client connects directly to an upstream MCP server or automatically executes discovered tools.

Returned `MCPTool` values preserve the public title, input JSON schema, and the four annotations Core returns: `readOnlyHint`, `destructiveHint`, `idempotentHint`, and `openWorldHint`. Core currently drops upstream output schemas and annotation titles; the parser can retain an output schema only if a compatible Core response starts returning one. The four booleans are untrusted UI hints. Core remains the sole authority for permission checks; clients must not use annotations to authorize or bypass a tool call.

## Streamable HTTP session support

The pinned Core proxy at `/api/gateway/mcp/proxy/` is a stateless JSON-RPC POST handler. It responds to `initialize` with the fixed protocol version `2024-11-05`, accepts `notifications/initialized` with HTTP 204, and implements tools/resources/ping. It does not negotiate the client's offered version, issue or consume `MCP-Session-Id`, expose SSE GET streams, or terminate sessions with DELETE. There is therefore no compatible session lifecycle to wrap with the official Python/TypeScript MCP clients at this Core pin. This SDK does not claim native session support; adding an upstream dependency now would advertise an unqualified transport. The required Core work is described in [ADR-002](adr/ADR-002-mcp-session-boundary.md).

Core's available proxy methods are not the same as general MCP server capabilities. Prompts, subscriptions, logging, completion, sampling, roots, and tasks are not exposed through this Core proxy and are not supported here.

`MCPAdminClient` is a separate read-only client. Configure it with an administrator token provider; never reuse inference or runtime credentials. Core enforces identity, organization, policy, scopes, and audit. JSON-RPC errors in HTTP 200 responses remain errors, and the SDK does not replay tool-call POSTs.
