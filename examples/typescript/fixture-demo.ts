import {
  GatewayClient,
  GatewayConfig,
  MCPClient,
  MCPConfig,
} from "../../typescript/src/index.js";

const fakeFetch: typeof fetch = async (input, init) => {
  const url = new URL(input instanceof Request ? input.url : input.toString());
  if (url.pathname.endsWith("/v1/models")) {
    return Response.json({ object: "list", data: [{ id: "aidome/workspace-chat", owned_by: "aidome" }] });
  }
  const body = JSON.parse(String(init?.body)) as { id: string; method: string };
  const result = body.method === "tools/list"
    ? { tools: [{ name: "gh__search", description: "Synthetic fixture", inputSchema: { type: "object" } }] }
    : { content: [{ type: "text", text: "fixture only" }], isError: false };
  return Response.json({ jsonrpc: "2.0", id: body.id, result });
};

async function main(): Promise<void> {
  const inference = new GatewayClient(new GatewayConfig({
    baseURL: "https://fixture.invalid/v1",
    tokenProvider: () => "synthetic-inference-token",
    fetch: fakeFetch,
  }));
  console.log("Models:", (await inference.listModels()).data.map((model) => model.id));
  inference.close();

  const mcp = new MCPClient(new MCPConfig({
    baseURL: "https://fixture.invalid",
    tokenProvider: () => "synthetic-runtime-token",
    fetch: fakeFetch,
  }));
  const tools = await mcp.toolsList("gh");
  console.log("Tools:", tools.map((tool) => tool.name));
  console.log("Tool result:", await mcp.toolsCall("gh", tools[0]!.name, { query: "fixture" }));
  mcp.close();
}

void main();
