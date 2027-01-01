"""Private URL, JSON, and size-limit functions shared by every client."""

from __future__ import annotations

import json
from collections.abc import AsyncIterable, AsyncIterator, Callable, Iterable, Iterator
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from .errors import ProtocolError, ValidationError


class InvalidJSONError(ValueError):
    """The content is not JSON. Callers choose the public error."""


def parse_base_url(value: str, *, check_transport: Callable[[str, str], None]) -> str:
    """Return the base URL without surrounding whitespace, trailing slashes, or empty ?/#.

    ``check_transport`` receives the scheme and host, and raises if they are not allowed.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("A Gateway base URL is required")
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise ValidationError("Gateway base URL is invalid") from None
    if parsed.scheme not in {"https", "http"} or not hostname:
        raise ValidationError("Gateway base URL must be an absolute HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("Gateway base URL must not include credentials")
    if parsed.query or parsed.fragment:
        raise ValidationError("Gateway base URL must not include a query or fragment")
    check_transport(parsed.scheme, hostname)

    decoded_path = unquote(parsed.path)
    if any(segment in {".", ".."} for segment in decoded_path.split("/")):
        raise ValidationError("Gateway base URL path must not contain traversal segments")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def decode_json(content: bytes | str) -> Any:
    """Decode one JSON document or raise :class:`InvalidJSONError`."""
    try:
        return json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise InvalidJSONError("invalid JSON") from None


def _too_large() -> ProtocolError:
    return ProtocolError(
        "Gateway response exceeded the configured size limit", code="response_too_large"
    )


def limit_stream(chunks: Iterable[bytes], max_bytes: int) -> Iterator[bytes]:
    """Yield chunks until their total size passes ``max_bytes``, then raise."""
    total = 0
    for chunk in chunks:
        total += len(chunk)
        if total > max_bytes:
            raise _too_large()
        yield chunk


async def limit_stream_async(chunks: AsyncIterable[bytes], max_bytes: int) -> AsyncIterator[bytes]:
    """Async variant of :func:`limit_stream`."""
    total = 0
    async for chunk in chunks:
        total += len(chunk)
        if total > max_bytes:
            raise _too_large()
        yield chunk


def check_declared_length(content_length: str | None, max_bytes: int) -> None:
    """Refuse a response whose Content-Length is already over the limit."""
    try:
        declared = int(content_length) if content_length else 0
    except ValueError:
        return
    if declared > max_bytes:
        raise _too_large()
