# ADR-001: Separate Gateway and MCP client boundaries

- Status: Accepted for the local 0.1.0-dev implementation
- Date: 2026-12-17

## Context

The target repo was empty apart from its Apache license. The current Core default branch mounts OpenAI-style inference endpoints and separate MCP runtime/admin endpoints. MCP authorization is tenant-, role-, and PAT-scope-aware. A source document's service-PAT example conflicts with its explicit Human-PAT rule and Core's real-auth tests.

## Decision

- Keep inference, runtime MCP, and administrator MCP configuration separate. Every client gets an explicit URL and token provider; no client copies tokens or cookies to another origin.
- Build inference helpers on the official OpenAI and Anthropic SDKs. Preserve their request/response objects and set retries to zero. OpenAI uses an exact Gateway URL ending in one `/v1`; Anthropic uses the same configured Gateway root with its native `/v1/messages` path.
- Implement only a small allowlist of MCP JSON-RPC operations through Core's per-server proxy. The SDK never connects directly to a registered upstream, automatically executes returned tools, retries POST, or invents an authorization decision.
- Keep the Core Streamable HTTP protocol implementation behind Core. The SDK does not fork the full MCP transport in v0.1; an official transport adapter needs separately qualified SDK/server interoperability.
- Keep OpenAI/Anthropic SDK imports lazy and optional. A base package import performs no network call and does not require either SDK.
- Allow plain HTTP only for explicitly enabled loopback fixtures. For normal use, require HTTPS, prohibit URL credentials/query/fragments, disable redirects, bound the SDK's JSON response body, and make GET retries bounded and opt-in.
- Include the candidate package names and Apache-2.0 code license locally, but do not publish. Name ownership, IP/security review, and release approval remain unverified.

## Consequences

The SDK is a convenience boundary, not another gateway, policy engine, token issuer, provider router, MCP server, or tool executor. Mounted but unqualified native endpoints remain documented as route-only evidence. Live compatibility and air-gapped installation still need authorized environment qualification.
