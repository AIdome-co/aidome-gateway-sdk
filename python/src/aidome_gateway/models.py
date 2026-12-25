"""Typed, exact model metadata returned by the AI Gateway."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from .errors import ProtocolError, ValidationError

_MODEL_ID_MAX = 512
_SENSITIVE_EXTRA_KEY = re.compile(
    r"token|secret|credential|password|authorization|api.?key|private.?key|cookie|provider.?config",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Public price fields; absent values remain ``None`` and zero stays zero."""

    input: float | None = None
    output: float | None = None
    prompt: str | None = None
    completion: str | None = None
    input_cost_per_1k: float | None = None
    output_cost_per_1k: float | None = None
    raw: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    object: str
    created: int | None
    owned_by: str | None
    pricing: ModelPricing | None
    supported_parameters: tuple[str, ...] | None
    extra: dict[str, Any]
    # Limits and input types, when the gateway states them. ``None`` means unknown.
    context_length: int | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    input_modalities: tuple[str, ...] | None = None
    output_modalities: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ModelList:
    object: str
    data: tuple[ModelInfo, ...]


@dataclass(frozen=True, slots=True)
class ModelInfoDetails:
    mode: str | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    max_tokens: int | None = None
    supports_vision: bool | None = None
    supports_pdf_input: bool | None = None
    supports_reasoning: bool | None = None
    supports_function_calling: bool | None = None
    input_cost_per_token: float | None = None
    output_cost_per_token: float | None = None
    extra: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ModelCatalogEntry:
    model_name: str
    model_info: ModelInfoDetails


@dataclass(frozen=True, slots=True)
class ModelCatalog:
    data: tuple[ModelCatalogEntry, ...]


def parse_model_info(value: object) -> ModelCatalog:
    if not isinstance(value, dict) or not isinstance(value.get("data"), list):
        raise ProtocolError(
            "Gateway model info response had an unexpected shape", code="invalid_model_info"
        )
    allowed = {
        "mode",
        "max_input_tokens",
        "max_output_tokens",
        "max_tokens",
        "supports_vision",
        "supports_pdf_input",
        "supports_reasoning",
        "supports_function_calling",
        "input_cost_per_token",
        "output_cost_per_token",
    }
    rows: list[ModelCatalogEntry] = []
    for row in value["data"]:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("model_name"), str)
            or not isinstance(row.get("model_info"), dict)
        ):
            raise ProtocolError(
                "Gateway model info response contained an invalid row", code="invalid_model_info"
            )
        info = row["model_info"]
        for key in ("mode",):
            if key in info and not isinstance(info[key], str):
                raise ProtocolError(
                    "Gateway model info response contained an invalid field",
                    code="invalid_model_info",
                )
        for key in ("max_input_tokens", "max_output_tokens", "max_tokens"):
            if key in info and (
                not isinstance(info[key], int) or isinstance(info[key], bool) or info[key] < 0
            ):
                raise ProtocolError(
                    "Gateway model info response contained an invalid field",
                    code="invalid_model_info",
                )
        for key in (
            "supports_vision",
            "supports_pdf_input",
            "supports_reasoning",
            "supports_function_calling",
        ):
            if key in info and not isinstance(info[key], bool):
                raise ProtocolError(
                    "Gateway model info response contained an invalid field",
                    code="invalid_model_info",
                )
        for key in ("input_cost_per_token", "output_cost_per_token"):
            if key in info and _number(info[key], key) is None:
                raise ProtocolError(
                    "Gateway model info response contained an invalid field",
                    code="invalid_model_info",
                )
        clean = {key: info[key] for key in allowed if key in info}
        details = ModelInfoDetails(
            mode=clean.get("mode"),
            max_input_tokens=clean.get("max_input_tokens"),
            max_output_tokens=clean.get("max_output_tokens"),
            max_tokens=clean.get("max_tokens"),
            supports_vision=clean.get("supports_vision"),
            supports_pdf_input=clean.get("supports_pdf_input"),
            supports_reasoning=clean.get("supports_reasoning"),
            supports_function_calling=clean.get("supports_function_calling"),
            input_cost_per_token=clean.get("input_cost_per_token"),
            output_cost_per_token=clean.get("output_cost_per_token"),
            extra={
                key: _safe_json(item)
                for key, item in info.items()
                if key not in allowed and not _SENSITIVE_EXTRA_KEY.search(key)
            },
        )
        rows.append(ModelCatalogEntry(model_name=row["model_name"], model_info=details))
    return ModelCatalog(data=tuple(rows))


def validate_model_id(model_id: str) -> str:
    """Validate without normalizing the provider-qualified identifier."""
    if not isinstance(model_id, str) or not model_id or len(model_id) > _MODEL_ID_MAX:
        raise ValidationError("Model ID must be a non-empty string of at most 512 characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in model_id):
        raise ValidationError("Model ID contains a control character")
    if any(segment in {".", ".."} for segment in model_id.split("/")):
        raise ValidationError("Model ID cannot be a URL traversal segment")
    return model_id


def _safe_json(value: Any, depth: int = 0) -> Any:
    if depth > 8:
        return None
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, str):
        return value[:4096]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [_safe_json(item, depth + 1) for item in value[:256]]
    if isinstance(value, dict):
        return {
            key: _safe_json(item, depth + 1)
            for key, item in list(value.items())[:256]
            if isinstance(key, str) and not _SENSITIVE_EXTRA_KEY.search(key)
        }
    return None


def _number(value: object, field: str) -> float | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ProtocolError(f"Gateway returned invalid model {field}", code="invalid_model")
    return float(value)


def _positive_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _string_tuple(value: object) -> tuple[str, ...] | None:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(value)
    return None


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

    price_value = value.get("pricing")
    if price_value is None and any(k in value for k in ("input_cost_per_1k", "output_cost_per_1k")):
        price_value = {
            k: value[k] for k in ("input_cost_per_1k", "output_cost_per_1k") if k in value
        }
    pricing = None
    if price_value is not None:
        if not isinstance(price_value, dict):
            raise ProtocolError("Gateway returned invalid model pricing", code="invalid_model")
        pricing = ModelPricing(
            input=_number(price_value.get("input"), "pricing"),
            output=_number(price_value.get("output"), "pricing"),
            input_cost_per_1k=_number(price_value.get("input_cost_per_1k"), "pricing"),
            output_cost_per_1k=_number(price_value.get("output_cost_per_1k"), "pricing"),
            prompt=price_value.get("prompt")
            if isinstance(price_value.get("prompt"), str)
            else None,
            completion=price_value.get("completion")
            if isinstance(price_value.get("completion"), str)
            else None,
            raw=_safe_json(price_value),
        )
        if any(
            key in price_value and not isinstance(price_value[key], str)
            for key in ("prompt", "completion")
        ):
            raise ProtocolError("Gateway returned invalid per-token pricing", code="invalid_model")

    supported = value.get("supported_parameters")
    if supported is not None and (
        not isinstance(supported, list) or not all(isinstance(p, str) for p in supported)
    ):
        raise ProtocolError("Gateway returned invalid supported parameters", code="invalid_model")
    known = {
        "id",
        "object",
        "created",
        "owned_by",
        "pricing",
        "supported_parameters",
        "input_cost_per_1k",
        "output_cost_per_1k",
    }
    extra = {
        key: _safe_json(item)
        for key, item in value.items()
        if key not in known and not _SENSITIVE_EXTRA_KEY.search(key)
    }
    architecture = value.get("architecture")
    if not isinstance(architecture, dict):
        architecture = {}
    return ModelInfo(
        id=model_id,
        object=kind,
        created=created,
        owned_by=owned_by,
        pricing=pricing,
        supported_parameters=tuple(supported) if supported is not None else None,
        extra=extra,
        context_length=_positive_int(value.get("context_length")),
        max_input_tokens=_positive_int(value.get("max_input_tokens")),
        max_output_tokens=_positive_int(value.get("max_output_tokens")),
        input_modalities=_string_tuple(architecture.get("input_modalities")),
        output_modalities=_string_tuple(architecture.get("output_modalities")),
    )


def parse_model_list(value: object) -> ModelList:
    if not isinstance(value, dict) or value.get("object") != "list":
        raise ProtocolError("Gateway model list had an unexpected shape", code="invalid_model_list")
    data = value.get("data")
    if not isinstance(data, list):
        raise ProtocolError("Gateway model list omitted its data array", code="invalid_model_list")
    return ModelList(object="list", data=tuple(_model_info(item) for item in data))


def parse_model(value: Any) -> ModelInfo:
    return _model_info(value)
