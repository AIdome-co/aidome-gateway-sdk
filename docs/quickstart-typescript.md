# Node.js quickstart

Requires Node.js 22 or newer. Install the SDK from an approved package cache or registry:

```bash
cd typescript && npm ci && npm pack
# From a consuming Node project, install the local tarball:
npm install /path/to/aidome-gateway-sdk/typescript/aidome-gateway-sdk-0.2.0-dev.0.tgz
```

```ts
import { GatewayConfig, createOpenAIClient } from "@aidome/gateway-sdk";

const config = new GatewayConfig({
  baseURL: "https://gateway.example.test/v1",
  tokenProvider: () => process.env.AIDOME_AI_GATEWAY_TOKEN ?? "",
  timeoutMs: 30_000,
});
const client = createOpenAIClient(config);
const response = await client.chat.completions.create({
  model: "openrouter/mistralai/mistral-small-24b-instruct-2501",
  messages: [{ role: "user", content: "Summarize this synthetic example." }],
});
console.log(response.choices[0]?.message.content);
```

`createOpenAIClient` and `createAsyncOpenAIClient` return the official OpenAI Node client; its API is promise-based. `createAnthropicClient` returns the official Anthropic client and sends the Gateway's Bearer Messages dialect. These factories resolve the token when the native client is constructed. Use separate configurations for inference, MCP runtime, and MCP administrator credentials.

See [authentication](authentication.md), [MCP](mcp.md), and [compatibility](compatibility.md).
