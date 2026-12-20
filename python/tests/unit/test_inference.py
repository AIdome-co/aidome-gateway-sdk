from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest

from aidome_gateway import (
    GatewayConfig,
    anthropic_client,
    async_anthropic_client,
    async_openai_client,
    extract_stream_metadata,
    openai_client,
)


def _config(url: str = "https://gateway.example.test/prefix/v1") -> GatewayConfig:
    return GatewayConfig(url, lambda: "native-token")


def test_official_openai_and_anthropic_clients_use_gateway_paths_and_headers() -> None:
    calls: list[tuple[str, str, str | None]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(
            (
                str(request.url),
                request.headers.get("authorization", ""),
                request.headers.get("anthropic-version"),
            )
        )
        if str(request.url).endswith("/chat/completions"):
            payload: dict[str, Any] = {
                "id": "chatcmpl-fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "openrouter/vendor/model",
                "choices": [],
            }
        elif str(request.url).endswith("/embeddings"):
            payload = {
                "object": "list",
                "data": [{"object": "embedding", "embedding": [0.1, 0.2], "index": 0}],
                "model": "aidome/embedding-fixture",
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            }
        else:
            payload = {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-fixture",
                "content": [],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        return httpx2.Response(200, json=payload)

    openai = openai_client(_config(), httpx_transport=httpx2.MockTransport(handler))
    try:
        openai.chat.completions.create(
            model="openrouter/vendor/model", messages=[{"role": "user", "content": "fixture"}]
        )
        raw_response = openai.responses.with_raw_response.create(
            model="openrouter/vendor/model", input="fixture"
        )
        raw_response.http_response.close()
        openai.embeddings.create(model="aidome/embedding-fixture", input="fixture")
    finally:
        openai.close()

    anthropic = anthropic_client(_config(), httpx_transport=httpx2.MockTransport(handler))
    try:
        anthropic.messages.create(
            model="claude-fixture", max_tokens=1, messages=[{"role": "user", "content": "fixture"}]
        )
    finally:
        anthropic.close()

    assert [call[0].removeprefix("https://gateway.example.test") for call in calls] == [
        "/prefix/v1/chat/completions",
        "/prefix/v1/responses",
        "/prefix/v1/embeddings",
        "/prefix/v1/messages",
    ]
    assert all(call[1] == "Bearer native-token" for call in calls)
    assert calls[3][2] == "2023-06-01"


def test_official_openai_tool_calls_preserve_unicode_and_tool_payloads() -> None:
    requests: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl-tool-fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "aidome/workspace-chat",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "Café ☕",
                            "tool_calls": [
                                {
                                    "id": "call-fixture",
                                    "type": "function",
                                    "function": {
                                        "name": "lookup",
                                        "arguments": '{"query":"café"}',
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    client = openai_client(_config(), httpx_transport=httpx2.MockTransport(handler))
    try:
        result = client.chat.completions.create(
            model="aidome/workspace-chat",
            messages=[{"role": "user", "content": "Café, please look this up"}],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "description": "Look up a fixture",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                        },
                    },
                }
            ],
        )
    finally:
        client.close()

    assert result.choices[0].message.content == "Café ☕"
    assert result.choices[0].message.tool_calls[0].function.arguments == '{"query":"café"}'
    assert requests[0]["messages"][0]["content"] == "Café, please look this up"
    assert requests[0]["tools"][0]["function"]["name"] == "lookup"


@pytest.mark.parametrize("factory", [openai_client, anthropic_client])
def test_native_errors_keep_safe_metadata_and_redact_body(
    factory: Any, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            403,
            json={
                "error": {
                    "code": "policy_blocked",
                    "message": "SYNTHETIC_SECRET_BODY",
                }
            },
            headers={
                "x-request-id": "req-safe-42",
                "retry-after": "Thu, 01 Jan 1970 00:00:00 GMT",
            },
        )

    client = factory(_config(), httpx_transport=httpx2.MockTransport(handler))
    try:
        with pytest.raises(Exception) as caught:
            if factory is openai_client:
                client.models.list()
            else:
                client.messages.create(
                    model="claude-fixture",
                    max_tokens=1,
                    messages=[{"role": "user", "content": "fixture"}],
                )
    finally:
        client.close()

    error = caught.value
    assert "SYNTHETIC_SECRET_BODY" not in str(error)
    assert "SYNTHETIC_SECRET_BODY" not in repr(error)
    assert "SYNTHETIC_SECRET_BODY" not in caplog.text
    assert getattr(error, "status_code", None) == 403
    assert getattr(error, "request_id", None) == "req-safe-42"
    assert error.response.headers["retry-after"] == "Thu, 01 Jan 1970 00:00:00 GMT"
    if factory is openai_client:
        assert getattr(error, "code", None) == "policy_blocked"
    else:
        assert error.body["error"]["code"] == "policy_blocked"


@pytest.mark.asyncio
async def test_official_async_factories_preserve_native_promise_api() -> None:
    async def handler(request: httpx2.Request) -> httpx2.Response:
        if str(request.url).endswith("/chat/completions"):
            payload = {
                "id": "chatcmpl-fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "aidome/workspace-chat",
                "choices": [],
            }
        else:
            payload = {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": "claude-fixture",
                "content": [],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        return httpx2.Response(200, json=payload)

    async_openai = async_openai_client(_config(), httpx_transport=httpx2.MockTransport(handler))
    try:
        await async_openai.chat.completions.create(
            model="aidome/workspace-chat", messages=[{"role": "user", "content": "fixture"}]
        )
    finally:
        await async_openai.close()

    async_anthropic = async_anthropic_client(
        _config(), httpx_transport=httpx2.MockTransport(handler)
    )
    try:
        await async_anthropic.messages.create(
            model="claude-fixture", max_tokens=1, messages=[{"role": "user", "content": "fixture"}]
        )
    finally:
        await async_anthropic.close()


def test_openai_stream_remains_incremental_and_exposes_final_metadata() -> None:
    stream_state = {"final_sent": False}

    class SplitStream(httpx2.SyncByteStream):
        def __iter__(self):
            first_event = (
                b'data: {"id":"chunk-1","choices":[{"index":0,"delta":{"content":"caf\xc3\xa9"},'
                b'"finish_reason":null}]}\n\n'
            )
            split_at = first_event.index(b"\xc3") + 1
            yield first_event[:split_at]
            yield first_event[split_at:]
            stream_state["final_sent"] = True
            yield (
                b'data: {"id":"chunk-2","choices":[{"index":0,"delta":{},'
                b'"finish_reason":"stop"}],"aidome":{"reasoning":'
                b'{"requested":"high","applied":"medium","clamped":true}}}\n\n'
            )
            yield b"data: [DONE]\n\n"

        def close(self) -> None:
            return None

    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, stream=SplitStream()
        )

    client = openai_client(_config(), httpx_transport=httpx2.MockTransport(handler))
    try:
        stream = client.chat.completions.create(
            model="aidome/workspace-chat",
            messages=[{"role": "user", "content": "fixture"}],
            stream=True,
        )
        iterator = iter(stream)
        first_chunk = next(iterator)
        assert first_chunk.choices[0].delta.content == "café"
        assert stream_state["final_sent"] is False
        chunks = [first_chunk, *iterator]
    finally:
        client.close()
    assert chunks[0].choices[0].delta.content == "café"
    metadata = extract_stream_metadata(chunks[-1].model_dump())
    assert metadata.reasoning is not None
    assert metadata.reasoning.requested == "high"
    assert metadata.reasoning.applied == "medium"
    assert metadata.reasoning.clamped is True


def test_openai_stream_close_cleans_up_the_response_body() -> None:
    stream_state = {"closed": False}

    class ClosingStream(httpx2.SyncByteStream):
        def __iter__(self):
            yield (
                b'data: {"id":"chunk-1","choices":[{"index":0,"delta":{"content":"first"},'
                b'"finish_reason":null}]}\n\n'
            )
            yield (
                b'data: {"id":"chunk-2","choices":[{"index":0,"delta":{},'
                b'"finish_reason":"stop"}]}\n\n'
            )

        def close(self) -> None:
            stream_state["closed"] = True

    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=ClosingStream(),
        )

    client = openai_client(_config(), httpx_transport=httpx2.MockTransport(handler))
    stream = client.chat.completions.create(
        model="aidome/workspace-chat",
        messages=[{"role": "user", "content": "fixture"}],
        stream=True,
    )
    try:
        first = next(iter(stream))
        assert first.choices[0].delta.content == "first"
        stream.close()
    finally:
        client.close()
    assert stream_state["closed"] is True


def _message_payload() -> dict[str, Any]:
    return {
        "id": "msg_fixture",
        "type": "message",
        "role": "assistant",
        "model": "claude-fixture",
        "content": [],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


def test_anthropic_client_refreshes_the_token_on_every_request() -> None:
    current = {"token": "t1"}
    resolutions = {"count": 0}
    seen: list[str] = []

    def provider() -> str:
        resolutions["count"] += 1
        return current["token"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx2.Response(200, json=_message_payload())

    client = anthropic_client(
        GatewayConfig("https://gateway.example.test/v1", provider),
        httpx_transport=httpx2.MockTransport(handler),
    )
    try:
        client.messages.create(
            model="claude-fixture", max_tokens=1, messages=[{"role": "user", "content": "first"}]
        )
        assert seen == ["Bearer t1"]
        current["token"] = "t2"
        client.messages.create(
            model="claude-fixture", max_tokens=1, messages=[{"role": "user", "content": "second"}]
        )
    finally:
        client.close()
    assert seen == ["Bearer t1", "Bearer t2"]
    assert resolutions["count"] == 3  # one bootstrap snapshot + one per request


@pytest.mark.asyncio
async def test_async_anthropic_client_refreshes_the_token_on_every_request() -> None:
    current = {"token": "t1"}
    resolutions = {"count": 0}
    seen: list[str] = []

    def provider() -> str:
        resolutions["count"] += 1
        return current["token"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx2.Response(200, json=_message_payload())

    client = async_anthropic_client(
        GatewayConfig("https://gateway.example.test/v1", provider),
        httpx_transport=httpx2.MockTransport(handler),
    )
    try:
        await client.messages.create(
            model="claude-fixture", max_tokens=1, messages=[{"role": "user", "content": "first"}]
        )
        assert seen == ["Bearer t1"]
        current["token"] = "t2"
        await client.messages.create(
            model="claude-fixture", max_tokens=1, messages=[{"role": "user", "content": "second"}]
        )
    finally:
        await client.close()
    assert seen == ["Bearer t1", "Bearer t2"]
    assert resolutions["count"] == 3  # one bootstrap snapshot + one per request


def test_openai_client_resolves_the_token_once_per_request() -> None:
    resolutions = {"count": 0}
    seen: list[str] = []

    def provider() -> str:
        resolutions["count"] += 1
        return f"tok-{resolutions['count']}"

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl-fixture",
                "object": "chat.completion",
                "created": 1,
                "model": "aidome/rotation-fixture",
                "choices": [],
            },
        )

    client = openai_client(
        GatewayConfig("https://gateway.example.test/v1", provider),
        httpx_transport=httpx2.MockTransport(handler),
    )
    try:
        for _ in range(2):
            client.chat.completions.create(
                model="aidome/rotation-fixture",
                messages=[{"role": "user", "content": "hi"}],
            )
    finally:
        client.close()
    assert seen == ["Bearer tok-2", "Bearer tok-3"]  # tok-1 is the constructor snapshot
    assert resolutions["count"] == 3
