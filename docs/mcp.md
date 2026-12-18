# MCP runtime and administrator access

`MCPClient` / `AsyncMCPClient` provide a narrow JSON-RPC wrapper over Core's authorized proxy. Supported methods are `tools/list`, `tools/call`, `resources/list`, and `resources/read`. Tool calls and resource reads require an explicit configured server slug. An aggregate `resources/list` may omit the slug and uses the tenant-scoped aggregate route.

```python
from aidome_gateway import MCPClient, MCPConfig

runtime = MCPClient(MCPConfig(
    base_url="https://gateway.example.test",
    token_provider=lambda: os.environ["AIDOME_MCP_RUNTIME_TOKEN"],
))
try:
    tools = runtime.tools.list("engineering")
    result = runtime.tools.call("engineering", tools[0].name, {"query": "status"})
    resources = runtime.resources.list("engineering")
    content = runtime.resources.read("engineering", resources[0]["uri"])
finally:
    runtime.close()
```

Core enforces user identity, tenant scope, server visibility, PAT capability scope, policy, and audit. The SDK sends `{slug}__{tool_name}` as required by Core, checks the JSON-RPC response ID, and treats errors in HTTP 200 as failures. It does not auto-call discovered tools, connect directly to upstream servers, retry a POST, or turn a denial into success.

`MCPAdminClient` is a separate read-only client. Configure it with an administrator token provider; never reuse inference or runtime configuration. Its only method is the source-confirmed, organization-scoped server list.

## Protocol limitation

Core's proxy also implements MCP Streamable HTTP `initialize`, protocol negotiation, sessions, notifications, and event streaming. This SDK does not implement or claim the full transport. Its narrow JSON-RPC calls omit `initialize` and session headers. They work only where the deployment permits stateless requests; if `AIDOME_MCP_SESSION_REQUIRED` is enabled, use a separately qualified official MCP transport. No full transport adapter is included in this release candidate.

Core may return a denial as a JSON-RPC error with HTTP 200. This SDK maps only source-shaped policy-denial errors to `PolicyDeniedError`; other remote JSON-RPC errors become `MCPRemoteError`. The server response text is not included in exception messages.
