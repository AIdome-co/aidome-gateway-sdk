from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aidome_gateway import (
    AsyncGatewayClient,
    AsyncMCPClient,
    GatewayConfig,
    MCPConfig,
    TransportError,
)


@pytest.mark.asyncio
async def test_async_model_client_and_mcp_use_bounded_injected_transports() -> None:
    calls: list[tuple[str, str]] = []

    async def model_handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, request.headers["authorization"]))
        return httpx.Response(
            200, json={"object": "list", "data": [{"id": "aidome/workspace-chat"}]}
        )

    config = GatewayConfig("https://gateway.example.test/v1", lambda: "async-token")
    async with AsyncGatewayClient(config, transport=httpx.MockTransport(model_handler)) as client:
        assert (await client.list_models()).data[0].id == "aidome/workspace-chat"

    async def mcp_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request.url.path, request.headers["authorization"]))
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": []}}
        )

    mcp_config = MCPConfig("https://gateway.example.test", lambda: "runtime-token")
    async with AsyncMCPClient(mcp_config, transport=httpx.MockTransport(mcp_handler)) as client:
        assert await client.tools.alist("gh") == []

    assert calls == [
        ("/v1/models", "Bearer async-token"),
        ("/api/gateway/mcp/proxy/gh/", "Bearer runtime-token"),
    ]


@pytest.mark.asyncio
async def test_async_cancellation_closes_response_and_closed_client_is_safe() -> None:
    started = asyncio.Event()
    closed = asyncio.Event()

    async def handler(_: httpx.Request) -> httpx.Response:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()
        return httpx.Response(200, json={"object": "list", "data": []})

    client = AsyncGatewayClient(
        GatewayConfig("https://gateway.example.test/v1", lambda: "token"),
        transport=httpx.MockTransport(handler),
    )
    request = asyncio.create_task(client.list_models())
    await started.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert closed.is_set()
    await client.aclose()
    await client.aclose()
    with pytest.raises(TransportError, match="client is closed"):
        await client.list_models()


@pytest.mark.asyncio
async def test_mcp_cancellation_after_dispatch_is_not_replayed() -> None:
    started = asyncio.Event()
    closed = asyncio.Event()
    calls = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": "unused", "result": {}})

    config = MCPConfig("https://gateway.example.test", lambda: "runtime-token")
    client = AsyncMCPClient(config, transport=httpx.MockTransport(handler))
    request = asyncio.create_task(client.tools.acall("gh", "write"))
    await started.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert closed.is_set()
    assert calls == 1
    await client.aclose()
