# AIdome Gateway SDK

First-party Python and Node.js helpers for calling a self-hosted AIdome AI Gateway and its MCP Gateway. The SDK uses the official OpenAI and Anthropic clients for inference and provides a small, allowlisted JSON-RPC helper for MCP. Core remains responsible for authentication, tenant isolation, policy, audit, and upstream routing.

**Version:** `0.2.0-dev` candidate. **Readiness:** local implementation candidate; licensed-instance qualification, IP/security approval, and publication are blocked. The repository is private and this work does not publish packages.

## Python

```bash
python -m pip install './python[openai,anthropic]'
```

```python
import os

from aidome_gateway import GatewayConfig, openai_client

gateway = GatewayConfig(
    base_url="https://gateway.example.test/v1",
    token_provider=lambda: os.environ["AIDOME_AI_GATEWAY_TOKEN"],
)
client = openai_client(gateway)
reply = client.chat.completions.create(
    model="openrouter/mistralai/mistral-small-24b-instruct-2501",
    messages=[{"role": "user", "content": "Hello"}],
)
print(reply.choices[0].message.content)
client.close()
```

The sync and async OpenAI factories preserve the upstream client API. The Anthropic factories use Messages against the Gateway root and Bearer authentication. Retries are disabled for native inference clients. All factories resolve the credential from the configured token provider on every request, so long-lived clients pick up rotated tokens; the constructor value is only a bootstrap snapshot.

## Node.js

```bash
cd typescript && npm ci && npm pack
# In a consuming Node project, install the resulting local tarball:
npm install /path/to/aidome-gateway-sdk/typescript/aidome-gateway-sdk-0.2.0-dev.0.tgz
```

```ts
import { GatewayConfig, createOpenAIClient } from "@aidome/gateway-sdk";

const config = new GatewayConfig({
  baseURL: "https://gateway.example.test/v1",
  tokenProvider: () => process.env.AIDOME_AI_GATEWAY_TOKEN ?? "",
});
const client = createOpenAIClient(config);
const reply = await client.chat.completions.create({
  model: "openrouter/mistralai/mistral-small-24b-instruct-2501",
  messages: [{ role: "user", content: "Hello" }],
});
console.log(reply.choices[0]?.message.content);
```

Node SDK methods return promises. `createAsyncOpenAIClient` is an alias that makes that behavior explicit. See the [quickstarts](docs/quickstart-python.md) and [runnable fixture examples](examples/).

## MCP

Runtime, inference, and administrator credentials use separate configurations. MCP runtime access requires a credential accepted by the installed Core and the operation's scopes. The SDK does not mint or infer credentials.

```python
from aidome_gateway import MCPClient, MCPConfig

mcp = MCPClient(MCPConfig(
    base_url="https://gateway.example.test",
    token_provider=lambda: os.environ["AIDOME_MCP_RUNTIME_TOKEN"],
))
tools = mcp.tools.list("engineering")
result = mcp.tools.call("engineering", tools[0].name, {"query": "status"})
mcp.close()
```

The client adds typed rerank, FIM, FIM SSE and model-info helpers. MCP remains a stateless Core JSON-RPC facade with typed tool annotations; annotations are descriptive hints and never authorize tool execution. Core at the verified pin does not implement session headers, GET streams, termination or protocol negotiation, so an official session client is blocked pending Core work. See [MCP limitations](docs/mcp.md).

## Microsoft Entra ID sign-in (`aidome-token`)

[`token-helper/`](token-helper/README.md) holds `aidome-token`, a separate command-line package that signs a developer in with their own Microsoft Entra ID, Google Workspace, Okta or Keycloak account and prints a Gateway token for coding tools. When discovery advertises CLI exchange, it exchanges the IdP token at `/api/client/v1/cli/exchange/` and reuses the cached gateway PAT until it is within an hour of expiry; `--refresh` forces a rotation. Older Core versions keep the legacy IdP-token behavior. The SDK's `aidome_token_provider()` / `aidomeTokenProvider()` runs it for you and caches the token in memory until it nearly expires ([Use it from the SDK](token-helper/README.md#use-it-from-the-sdk)). The helper securely caches identity-provider sign-in state and exchanged PATs, which the SDK itself never does. Codex, Goose, Hermes and Claude Code can run it themselves and renew the token on their own ([setup](token-helper/README.md#tools-that-run-the-helper-for-you)). Until the server lists a company's identity provider, `--issuer` and `--client-id` name it ([ADR-006](docs/adr/ADR-006-issuer-from-config.md)). See [ADR-003](docs/adr/ADR-003-entra-token-helper.md), [ADR-004](docs/adr/ADR-004-oidc-token-helper.md) and how [other open-source tools](docs/oss-references.md) sign in to a gateway. Until it is on PyPI, customers get it as an offline bundle ([internal packaging guide](docs/token-helper-manual-distribution.md)).

## Current evidence and boundaries

Source inspection pins this candidate to Core `7d544db37af0330fb2cf2e704f0a858f38a30ae6`. Deterministic fixtures cover local wire behavior. No licensed Gateway, customer data, production provider key, or real MCP server was used.

| Capability | State |
|---|---|
| Models and typed metadata; OpenAI chat/Responses/embeddings; Anthropic Messages | `SOURCE_VERIFIED`, `FIXTURE_TESTED`; live qualification `BLOCKED` |
| MCP tools/resources and annotations | `SOURCE_VERIFIED`, `FIXTURE_TESTED`; live tenant/policy qualification `BLOCKED` |
| Rerank, FIM, model-info and model pricing/capability metadata | `SOURCE_VERIFIED`, `FIXTURE_TESTED`; live profile qualification `BLOCKED` |
| MCP Streamable HTTP session transport | `PARTIAL`; session lifecycle absent in pinned Core |
| Files, batches, media, completions, videos | Routes exist; this SDK does not claim feature/provider qualification |
| Decision and governed vector stores | Not exposed; source/Jira prerequisites remain unqualified |
| Entra sign-in target in client discovery (`aidome-token`) | Fixture tests; Core change in review; live Entra qualification blocked |

See [compatibility](docs/compatibility.md), [migration notes](docs/migration-0.2.md), [security notes](docs/security.md), [errors](docs/errors.md), and [contributing](CONTRIBUTING.md). This prerelease is not a product entitlement and does not provide an AIdome Gateway.
