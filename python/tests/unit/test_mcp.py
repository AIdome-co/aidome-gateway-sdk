from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from aidome_gateway import (
    MCPClient,
    MCPConfig,
    MCPRemoteError,
    PolicyDeniedError,
    ProtocolError,
    UnsupportedCapabilityError,
    ValidationError,
)

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "fixtures"


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


def _config(token: str = "runtime-token") -> MCPConfig:
    return MCPConfig("https://gateway.example.test/prefix", lambda: token)


def test_mcp_list_call_and_read_use_gateway_proxy_and_scoped_identity() -> None:
    observed: list[tuple[str, dict[str, Any], str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        observed.append((request.url.path, body, request.headers["authorization"]))
        result_name = {
            "tools/list": "mcp-tools.json",
            "tools/call": "mcp-tool-call.json",
            "resources/list": "mcp-resources.json",
            "resources/read": "mcp-resource-read.json",
        }[body["method"]]
        response = _fixture(result_name)
        response["id"] = body["id"]
        return httpx.Response(200, json=response)

    with MCPClient(_config(), transport=httpx.MockTransport(handler)) as client:
        tools = client.tools.list("gh")
        result = client.tools.call("gh", "search", {"query": "synthetic"})
        resources = client.resources.list("gh")
        aggregate_resources = client.resources.list()
        contents = client.resources.read("gh", "gh://readme")

    assert [(tool.name, tool.server_slug) for tool in tools] == [("search", "gh")]
    assert tools[0].title == "Search"
    assert tools[0].output_schema is None
    assert tools[0].annotations is not None
    assert tools[0].annotations.read_only_hint is True
    assert tools[0].annotations.destructive_hint is False
    assert tools[0].annotations.idempotent_hint is True
    assert tools[0].annotations.open_world_hint is False
    assert result["isError"] is False
    assert resources[0]["uri"] == "fixture://readme"
    assert aggregate_resources[0]["uri"] == "fixture://readme"
    assert contents["contents"][0]["text"] == "synthetic resource"
    assert [item[0] for item in observed] == [
        "/prefix/api/gateway/mcp/proxy/gh/",
        "/prefix/api/gateway/mcp/proxy/gh/",
        "/prefix/api/gateway/mcp/proxy/gh/",
        "/prefix/api/gateway/mcp/proxy/",
        "/prefix/api/gateway/mcp/proxy/gh/",
    ]
    assert observed[1][1]["params"] == {"name": "gh__search", "arguments": {"query": "synthetic"}}
    assert observed[3][1]["params"] == {}
    assert observed[4][1]["params"] == {"uri": "gh://readme", "_server_slug": "gh"}
    assert all(item[2] == "Bearer runtime-token" for item in observed)


def test_mcp_policy_and_remote_errors_are_not_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        response = _fixture("mcp-policy-denied.json")
        response["id"] = body["id"]
        return httpx.Response(200, json=response)

    with MCPClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PolicyDeniedError) as caught:
            client.tools.call("gh", "blocked")
    assert caught.value.status_code == 200
    assert caught.value.rpc_code == -32000
    assert "Policy denied" not in repr(caught.value)

    def remote_error(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "error": {"code": -32603, "message": "upstream secret"},
            },
        )

    with MCPClient(_config(), transport=httpx.MockTransport(remote_error)) as client:
        with pytest.raises(MCPRemoteError) as caught:
            client.tools.call("gh", "search")
    assert "upstream secret" not in str(caught.value)

    def ambiguous_scope(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "error": {"code": -32000, "message": "scope required"},
            },
        )

    with MCPClient(_config(), transport=httpx.MockTransport(ambiguous_scope)) as client:
        with pytest.raises(MCPRemoteError):
            client.tools.call("gh", "search")


def test_mcp_annotations_reject_wrong_hint_types() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "tools": [{"name": "gh__search", "annotations": {"readOnlyHint": "yes"}}]
                },
            },
        )

    with MCPClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProtocolError):
            client.tools.list("gh")


def test_mcp_rejects_unknown_operation_bad_arguments_and_mismatched_response_id() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "wrong-id", "result": {}})

    with MCPClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnsupportedCapabilityError):
            client.rpc("prompts/list")
        with pytest.raises(ValidationError):
            client.tools.call("gh", "search", [])  # type: ignore[arg-type]
        assert calls == 0
        with pytest.raises(ProtocolError):
            client.tools.list("gh")
    assert calls == 1

    def bad_resources(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {"resources": [{"name": "missing-uri"}]},
            },
        )

    with MCPClient(_config(), transport=httpx.MockTransport(bad_resources)) as client:
        with pytest.raises(ProtocolError):
            client.resources.list("gh")

    def bool_error_code(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "error": {"code": True, "message": "invalid code type"},
            },
        )

    with MCPClient(_config(), transport=httpx.MockTransport(bool_error_code)) as client:
        with pytest.raises(ProtocolError):
            client.tools.call("gh", "search")


def test_mcp_admin_uses_separate_explicit_credential() -> None:
    seen: list[tuple[str, str]] = []

    def runtime(_: httpx.Request) -> httpx.Response:
        raise AssertionError("runtime endpoint must not be contacted by admin listing")

    def admin(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers["authorization"]))
        return httpx.Response(200, json=[{"slug": "gh", "enabled": True}])

    admin_config = MCPConfig("https://gateway.example.test/prefix", lambda: "admin-only")
    with MCPClient(
        _config(),
        admin_config=admin_config,
        transport=httpx.MockTransport(runtime),
        admin_transport=httpx.MockTransport(admin),
    ) as client:
        assert client.admin.list_servers()[0]["slug"] == "gh"
    assert seen == [("/prefix/api/gateway/mcp/admin/servers/", "Bearer admin-only")]
