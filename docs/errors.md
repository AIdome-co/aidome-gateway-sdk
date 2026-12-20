# Errors, retries, and request outcomes

Direct SDK metadata and MCP calls map HTTP failures to typed `GatewayError` subclasses. Messages contain no response body or credential. Safe request ID, status, sanitized code, retry delay, and JSON-RPC code are available as fields.

| Condition | Error / behavior |
|---|---|
| Missing/rejected credential | `AuthenticationError`; never tries another credential |
| HTTP 403 | `ForbiddenError`; a verified `policy_blocked` machine code maps to `PolicyDeniedError` |
| MCP JSON-RPC policy error in HTTP 200 | `PolicyDeniedError` |
| Other MCP JSON-RPC error in HTTP 200 | `MCPRemoteError` |
| Invalid input or malformed response | `ValidationError` / `ProtocolError` |
| 404 / 409 / 422 / 429 / 5xx | `NotFoundError` / `ConflictError` / `ValidationError` / `RateLimitError` / `ServerError` |
| Redirect | `UnexpectedRedirectError`; it is not followed |
| Timed out or failed POST after dispatch | `IndeterminateOutcomeError`; no automatic replay |
| Timed out GET | `GatewayTimeoutError` |

GET retries are disabled by default. A `RetryPolicy` can enable at most five attempts with bounded delay and `Retry-After`. POST, inference content, and MCP operations are never automatically replayed. Native OpenAI and Anthropic errors retain their upstream types and retry behavior is configured to zero; Gateway response prose is redacted before parsing, while safe status, request ID, retry delay, and machine code remain available. Their streams remain owned by those clients.
