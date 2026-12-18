"""Typed, exact model metadata returned by the AI Gateway."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .errors import ProtocolError, ValidationError

_MODEL_ID_MAX = 512
_SENSITIVE_EXTRA_KEY = re.compile(
    r"token|secret|credential|password|authorization|api.?key|private.?key|cookie", re.I
)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    object: str
    created: int | None
    owned_by: str | None
    extra: dict[str, str | int | float | bool | None]


@dataclass(frozen=True, slots=True)
class ModelList:
    object: str
    data: tuple[ModelInfo, ...]


def validate_model_id(model_id: str) -> str:
    """Validate without normalizing the provider-qualified identifier."""
    if not isinstance(model_id, str) or not model_id or len(model_id) > _MODEL_ID_MAX:
        raise ValidationError("Model ID must be a non-empty string of at most 512 characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in model_id):
        raise ValidationError("Model ID contains a control character")
    if any(segment in {".", ".."} for segment in model_id.split("/")):
        raise ValidationError("Model ID cannot be a URL traversal segment")
    return model_id


def _model_info(value: object) -> ModelInfo:
    if not isinstance(value, dict):
        raise ProtocolError("Gateway model item was not an object", code="invalid_model")
    model_id = value.get("id")
    if not isinstance(model_id, str) or not model_id or len(model_id) > _MODEL_ID_MAX:
        raise ProtocolError("Gateway model item is missing a valid ID", code="invalid_model")
    try:
        validate_model_id(model_id)
    except ValidationError:
        raise ProtocolError("Gateway returned an invalid model ID", code="invalid_model") from None
    kind = value.get("object", "model")
    if kind != "model":
        raise ProtocolError(
            "Gateway returned an unknown model object type", code="unknown_model_type"
        )
    created = value.get("created")
    if created is not None and (not isinstance(created, int) or isinstance(created, bool)):
        raise ProtocolError("Gateway returned an invalid model timestamp", code="invalid_model")
    owned_by = value.get("owned_by")
    if owned_by is not None and not isinstance(owned_by, str):
        raise ProtocolError("Gateway returned an invalid model owner", code="invalid_model")
    extra: dict[str, str | int | float | bool | None] = {}
    for key, item in value.items():
        if key in {"id", "object", "created", "owned_by"} or _SENSITIVE_EXTRA_KEY.search(key):
            continue
        if item is None or isinstance(item, (str, int, float, bool)):
            if not isinstance(item, str) or len(item) <= 256:
                extra[key] = item
    return ModelInfo(id=model_id, object="model", created=created, owned_by=owned_by, extra=extra)


def parse_model_list(value: object) -> ModelList:
    if not isinstance(value, dict) or value.get("object") != "list":
        raise ProtocolError("Gateway model list had an unexpected shape", code="invalid_model_list")
    data = value.get("data")
    if not isinstance(data, list):
        raise ProtocolError("Gateway model list omitted its data array", code="invalid_model_list")
    return ModelList(object="list", data=tuple(_model_info(item) for item in data))


def parse_model(value: Any) -> ModelInfo:
    return _model_info(value)
