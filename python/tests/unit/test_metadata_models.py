from __future__ import annotations

import json
from pathlib import Path

import pytest

from aidome_gateway import (
    ProtocolError,
    ValidationError,
    extract_gateway_metadata,
    extract_stream_metadata,
)
from aidome_gateway.models import parse_model, parse_model_list, validate_model_id

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "fixtures"


def test_shared_model_fixtures_parse_without_normalizing_or_leaking_sensitive_fields() -> None:
    listing = parse_model_list(json.loads((FIXTURES / "models.json").read_text()))
    model = parse_model(json.loads((FIXTURES / "model.json").read_text()))
    assert [item.id for item in listing.data] == [
        "openrouter/mistralai/mistral-small-24b-instruct-2501",
        "aidome/workspace-chat",
    ]
    assert model.id == "openrouter/mistralai/mistral-small-24b-instruct-2501"
    assert validate_model_id(model.id) == model.id
    with pytest.raises(ValidationError):
        validate_model_id("..")
    with pytest.raises(ProtocolError):
        parse_model({"id": "x", "object": "unknown"})
    redacted = parse_model({"id": "x", "api_key": "sensitive", "public_label": "fixture"})
    assert redacted.extra == {"public_label": "fixture"}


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
