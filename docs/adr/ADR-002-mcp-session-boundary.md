# ADR-002: MCP session transport requires Core protocol support

- Status: Accepted for the `0.2.0-dev` candidate
- Date: 2026-12-22

## Context

The requested native session client must use the official MCP Python and TypeScript libraries and must interoperate with the installed Core proxy without forcing an incompatible protocol version. In the AIdome Core main branch of 2026-12-20 (after Core v3.26.0), `/api/gateway/mcp/proxy/` is a Django JSON-RPC POST view. It returns protocol version `2024-11-05` in initialize, no session header, HTTP 204 for `notifications/initialized`, and JSON responses for tools/resources methods. It has no session-store lifecycle, GET SSE, or DELETE handling.

## Decision

Keep the existing stateless `MCPClient` / `AsyncMCPClient` facade and do not add the upstream MCP dependencies or advertise a session-capable class against this Core contract. An official transport cannot qualify version negotiation or session establishment where Core supplies neither the session protocol nor a negotiated version. This is a Core-side prerequisite.

## Consequences

The compatibility matrix marks session support `PARTIAL` and live status `BLOCKED`. Once Core implements and tests the official Streamable HTTP lifecycle, the SDK can pin compatible official MCP library versions and add a separately named client with session isolation, cancellation, expiry and cleanup tests. No direct upstream MCP connection is allowed.
