"""Run model and MCP examples without a network or provider credentials."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from aidome_gateway import GatewayClient, GatewayConfig, MCPClient, MCPConfig

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/v1/models"):
        return httpx.Response(200, json=fixture("models.json"))
    body = json.loads(request.content)
    response_name = {
        "tools/list": "mcp-tools.json",
        "tools/call": "mcp-tool-call.json",
    }[body["method"]]
    response = fixture(response_name)
    response["id"] = body["id"]
    return httpx.Response(200, json=response)


def main() -> None:
    with GatewayClient(
        GatewayConfig("https://fixture.invalid/v1", lambda: "synthetic-token"),
        transport=httpx.MockTransport(handler),
    ) as gateway:
        print("Models:", [model.id for model in gateway.list_models().data])

    with MCPClient(
        MCPConfig("https://fixture.invalid", lambda: "synthetic-runtime-token"),
        transport=httpx.MockTransport(handler),
    ) as mcp:
        tools = mcp.tools.list("gh")
        print("Tools:", [tool.name for tool in tools])
        print("Tool result:", mcp.tools.call("gh", tools[0].name, {"query": "fixture"}))


if __name__ == "__main__":
    main()
