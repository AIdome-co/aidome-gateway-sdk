"""Extract optional AIdome metadata without changing native client responses."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ReasoningMetadata:
    requested: str | None = None
    applied: str | None = None
    clamped: bool | None = None


@dataclass(frozen=True, slots=True)
class GatewayMetadata:
    reasoning: ReasoningMetadata | None = None
    request_id: str | None = None


def _mapping(value: object) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    extra = getattr(value, "model_extra", None)
    return extra if isinstance(extra, Mapping) else None


def _header(headers: Mapping[str, str] | None, name: str) -> str | None:
    if headers is None:
        return None
    for key, value in headers.items():
        if key.lower() == name.lower() and isinstance(value, str):
            return value
    return None


def extract_gateway_metadata(
    body: object | None = None,
    headers: Mapping[str, str] | None = None,
) -> GatewayMetadata:
    """Read reasoning values from the AIdome body key or optional headers."""
    top = _mapping(body)
    if top is None:
        top = {}
    aidome = _mapping(top.get("aidome")) or {}
    reasoning_data = _mapping(aidome.get("reasoning")) or {}

    requested = reasoning_data.get("requested")
    applied = reasoning_data.get("applied")
    if not isinstance(requested, str):
        requested = _header(headers, "X-AIdome-Reasoning-Requested")
    if not isinstance(applied, str):
        applied = _header(headers, "X-AIdome-Reasoning-Applied")

    clamped = reasoning_data.get("clamped")
    if not isinstance(clamped, bool):
        raw_clamped = _header(headers, "X-AIdome-Reasoning-Clamped")
        clamped = (
            raw_clamped.lower() == "true"
            if raw_clamped and raw_clamped.lower() in {"true", "false"}
            else None
        )

    reasoning = None
    if requested is not None or applied is not None or clamped is not None:
        reasoning = ReasoningMetadata(requested=requested, applied=applied, clamped=clamped)
    request_id = _header(headers, "X-AIdome-Request-Id") or _header(headers, "X-Request-ID")
    return GatewayMetadata(reasoning=reasoning, request_id=request_id)


def extract_stream_metadata(chunk: object) -> GatewayMetadata:
    """Inspect one native stream chunk; the caller continues to own the stream."""
    return extract_gateway_metadata(chunk)
