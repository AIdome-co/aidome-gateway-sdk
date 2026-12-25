from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from aidome_gateway import (
    GatewayClient,
    GatewayConfig,
    ProtocolError,
    ValidationError,
    extract_gateway_metadata,
    extract_stream_metadata,
)
from aidome_gateway.models import parse_model, parse_model_info, parse_model_list, validate_model_id

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "fixtures"


def test_shared_model_fixtures_parse_without_normalizing_or_leaking_sensitive_fields() -> None:
    listing = parse_model_list(json.loads((FIXTURES / "models.json").read_text()))
    model = parse_model(json.loads((FIXTURES / "model.json").read_text()))
    rich = parse_model(json.loads((FIXTURES / "model-rich.json").read_text()))
    assert [item.id for item in listing.data] == [
        "openrouter/mistralai/mistral-small-24b-instruct-2501",
        "aidome/workspace-chat",
    ]
    assert model.id == "openrouter/mistralai/mistral-small-24b-instruct-2501"
    assert validate_model_id(model.id) == model.id
    assert model.pricing is None
    listed = listing.data[0]
    assert listed.supported_parameters == ("tools", "temperature")
    assert listed.pricing is not None and listed.pricing.prompt == "0.000001"
    assert listed.pricing.completion == "0"
    assert rich.id == "openrouter/vendor/qualified-model"
    assert rich.pricing is not None and rich.pricing.output_cost_per_1k == 0
    assert rich.supported_parameters == ("tools", "temperature")
    assert rich.extra["architecture"]["input_modalities"] == ["text", "image"]
    assert rich.context_length == 32000 and rich.extra["context_length"] == 32000
    assert rich.max_input_tokens == 32000
    assert rich.max_output_tokens == 4096
    assert rich.input_modalities == ("text", "image")
    assert rich.output_modalities == ("text",)
    assert model.context_length is None and model.input_modalities is None
    odd = parse_model(
        {
            "id": "odd",
            "context_length": "32000",
            "max_output_tokens": True,
            "architecture": {"input_modalities": "text"},
        }
    )
    assert (odd.context_length, odd.max_output_tokens, odd.input_modalities) == (None, None, None)
    assert odd.extra["context_length"] == "32000"
    assert rich.extra["public_metadata"] == {"nested": ["kept"]}
    assert "provider_configuration" not in rich.extra
    assert parse_model({"id": "legacy", "input_cost_per_1k": 0}).pricing.input_cost_per_1k == 0
    with pytest.raises(ValidationError):
        validate_model_id("..")
    with pytest.raises(ProtocolError):
        parse_model({"id": "x", "object": "unknown"})
    redacted = parse_model({"id": "x", "api_key": "sensitive", "public_label": "fixture"})
    assert redacted.extra == {"public_label": "fixture"}
    with pytest.raises(ProtocolError):
        parse_model({"id": "x", "supported_parameters": "tools"})


def test_gateway_metadata_reads_optional_body_and_headers() -> None:
    from_body = extract_gateway_metadata(
        {"aidome": {"reasoning": {"requested": "high", "applied": "medium", "clamped": True}}}
    )
    from_header = extract_gateway_metadata(
        headers={
            "x-aidome-reasoning-requested": "high",
            "x-aidome-reasoning-applied": "medium",
            "x-aidome-reasoning-clamped": "true",
            "x-aidome-request-id": "req-123",
        }
    )
    assert from_body.reasoning is not None and from_body.reasoning.clamped is True
    assert from_header.reasoning is not None and from_header.reasoning.applied == "medium"
    assert from_header.request_id == "req-123"
    assert extract_stream_metadata({}).reasoning is None


def test_model_info_rerank_fim_stream_and_cancel_share_current_core_contract() -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.url.path, body))
        if request.url.path.endswith("/model/info"):
            return httpx.Response(200, json=json.loads((FIXTURES / "model-info.json").read_text()))
        if request.url.path.endswith("/rerank"):
            return httpx.Response(200, json=json.loads((FIXTURES / "rerank.json").read_text()))
        if body and body.get("stream"):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=b'data: {"choices":[{"delta":{"content":"x"}}]}\n\ndata: [DONE]\n\n',
            )
        return httpx.Response(200, json=json.loads((FIXTURES / "fim.json").read_text()))

    config = GatewayConfig("https://gateway.example.test/v1", lambda: "test-token")
    with GatewayClient(config, transport=httpx.MockTransport(handler)) as client:
        info = client.model_info()
        ranked = client.rerank("cohere/rerank", "query", ["first", "second"], top_n=2)
        fim = client.fim_completion("mistral/codestral", "before", suffix="after")
        stream = client.stream_fim_completion("mistral/codestral", "before")
        assert next(stream)["choices"][0]["delta"]["content"] == "x"
        stream.close()
    assert info.data[0].model_info.supports_function_calling is True
    assert info.data[0].model_info.input_cost_per_token == 0.000001
    assert ranked["results"][0]["index"] == 1
    assert fim["choices"][0]["message"]["content"] == "completion"
    assert calls[1][1] == {
        "model": "cohere/rerank",
        "query": "query",
        "documents": ["first", "second"],
        "top_n": 2,
    }
    assert calls[3][1]["stream"] is True


def test_rerank_result_validation_rejects_malformed_payload() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": "bad"}]})

    with GatewayClient(
        GatewayConfig("https://gateway.example.test/v1", lambda: "x"),
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(ProtocolError):
            client.rerank("cohere/rerank", "query", ["doc"])


def test_model_info_validates_capabilities_and_costs() -> None:
    with pytest.raises(ProtocolError):
        parse_model_info(
            {"data": [{"model_name": "x", "model_info": {"supports_function_calling": "yes"}}]}
        )
    with pytest.raises(ProtocolError):
        parse_model_info(
            {"data": [{"model_name": "x", "model_info": {"input_cost_per_token": -1}}]}
        )
