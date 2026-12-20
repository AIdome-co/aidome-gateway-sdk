"""Factories for the official native inference clients."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator
from datetime import UTC
from email.utils import format_datetime, parsedate_to_datetime
from typing import Any

from .auth import resolve_token
from .config import GatewayConfig
from .errors import ProtocolError

_SAFE_NATIVE_ERROR_VALUE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _native_error_code(content: bytes, headers: Any) -> str | None:
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json" and not content_type.endswith("+json"):
        return None
    try:
        body = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and _SAFE_NATIVE_ERROR_VALUE.fullmatch(code) else None


def _native_error_headers(headers: Any) -> dict[str, str]:
    safe: dict[str, str] = {"content-type": "application/json"}
    request_id = (
        headers.get("x-aidome-request-id")
        or headers.get("x-request-id")
        or headers.get("request-id")
    )
    if request_id and _SAFE_NATIVE_ERROR_VALUE.fullmatch(request_id):
        safe["x-request-id"] = request_id
        safe["request-id"] = request_id
    for name in ("x-aidome-request-id", "x-request-id", "request-id"):
        value = headers.get(name)
        if value and len(value) <= 128 and _SAFE_NATIVE_ERROR_VALUE.fullmatch(value):
            safe[name] = value
    retry_after = headers.get("retry-after")
    if retry_after and len(retry_after) <= 128:
        if _SAFE_NATIVE_ERROR_VALUE.fullmatch(retry_after):
            safe["retry-after"] = retry_after
        else:
            try:
                parsed = parsedate_to_datetime(retry_after)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                safe["retry-after"] = format_datetime(parsed.astimezone(UTC), usegmt=True)
            except (TypeError, ValueError, OverflowError):
                pass
    return safe


def _redacted_native_error_response(response: Any, request: Any, limit: int, httpx2: Any) -> Any:
    if response.status_code < 300:
        return response
    content = bytearray()
    try:
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > limit:
                raise ProtocolError(
                    "Gateway response exceeded the configured size limit",
                    code="response_too_large",
                )
    finally:
        original_headers = response.headers
        extensions = response.extensions
        response.close()
    code = _native_error_code(bytes(content), original_headers)
    error: dict[str, str] = {"message": "Gateway request failed"}
    if code:
        error["code"] = code
    safe_body = json.dumps({"error": error}, separators=(",", ":")).encode()
    return httpx2.Response(
        response.status_code,
        headers=_native_error_headers(original_headers),
        content=safe_body,
        extensions=extensions,
        request=request,
    )


async def _redacted_native_error_response_async(
    response: Any, request: Any, limit: int, httpx2: Any
) -> Any:
    if response.status_code < 300:
        return response
    content = bytearray()
    try:
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > limit:
                raise ProtocolError(
                    "Gateway response exceeded the configured size limit",
                    code="response_too_large",
                )
    finally:
        original_headers = response.headers
        extensions = response.extensions
        await response.aclose()
    code = _native_error_code(bytes(content), original_headers)
    error: dict[str, str] = {"message": "Gateway request failed"}
    if code:
        error["code"] = code
    safe_body = json.dumps({"error": error}, separators=(",", ":")).encode()
    return httpx2.Response(
        response.status_code,
        headers=_native_error_headers(original_headers),
        content=safe_body,
        extensions=extensions,
        request=request,
    )


def _bounded_httpx2(config: GatewayConfig, *, asynchronous: bool, transport: Any = None) -> Any:
    """Build an httpx2 transport wrapper without importing optional SDKs eagerly."""
    try:
        import httpx2
    except ImportError:
        raise ImportError("The inference clients require the httpx2 transport dependency") from None

    limit = config.max_response_bytes

    if asynchronous:

        class AsyncLimitedStream(httpx2.AsyncByteStream):
            def __init__(self, inner: Any) -> None:
                self.inner = inner

            async def __aiter__(self) -> AsyncIterator[bytes]:
                total = 0
                async for chunk in self.inner:
                    total += len(chunk)
                    if total > limit:
                        raise ProtocolError(
                            "Gateway response exceeded the configured size limit",
                            code="response_too_large",
                        )
                    yield chunk

            async def aclose(self) -> None:
                await self.inner.aclose()

        class AsyncBoundedTransport(httpx2.AsyncBaseTransport):
            def __init__(self) -> None:
                self.inner = transport or httpx2.AsyncHTTPTransport(verify=config.verify_tls)

            async def handle_async_request(self, request: Any) -> Any:
                token = await asyncio.to_thread(resolve_token, config.token_provider)
                request.headers["Authorization"] = f"Bearer {token}"
                response = await self.inner.handle_async_request(request)
                response = await _redacted_native_error_response_async(
                    response, request, limit, httpx2
                )
                return httpx2.Response(
                    response.status_code,
                    headers=response.headers,
                    stream=AsyncLimitedStream(response.stream),
                    extensions=response.extensions,
                    request=request,
                )

            async def aclose(self) -> None:
                await self.inner.aclose()

        return httpx2.AsyncClient(
            transport=AsyncBoundedTransport(),
            timeout=config.timeout_seconds,
            follow_redirects=False,
            headers={"Accept-Encoding": "identity"},
            limits=httpx2.Limits(
                max_connections=config.max_concurrency,
                max_keepalive_connections=min(20, config.max_concurrency),
            ),
        )

    class SyncLimitedStream(httpx2.SyncByteStream):
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def __iter__(self) -> Iterator[bytes]:
            total = 0
            for chunk in self.inner:
                total += len(chunk)
                if total > limit:
                    raise ProtocolError(
                        "Gateway response exceeded the configured size limit",
                        code="response_too_large",
                    )
                yield chunk

        def close(self) -> None:
            self.inner.close()

    class SyncBoundedTransport(httpx2.BaseTransport):
        def __init__(self) -> None:
            self.inner = transport or httpx2.HTTPTransport(verify=config.verify_tls)

        def handle_request(self, request: Any) -> Any:
            request.headers["Authorization"] = f"Bearer {resolve_token(config.token_provider)}"
            response = self.inner.handle_request(request)
            response = _redacted_native_error_response(response, request, limit, httpx2)
            return httpx2.Response(
                response.status_code,
                headers=response.headers,
                stream=SyncLimitedStream(response.stream),
                extensions=response.extensions,
                request=request,
            )

        def close(self) -> None:
            self.inner.close()

    return httpx2.Client(
        transport=SyncBoundedTransport(),
        timeout=config.timeout_seconds,
        follow_redirects=False,
        headers={"Accept-Encoding": "identity"},
        limits=httpx2.Limits(
            max_connections=config.max_concurrency,
            max_keepalive_connections=min(20, config.max_concurrency),
        ),
    )


def _openai_sync_http_client(config: GatewayConfig, transport: Any = None) -> Any:
    return _bounded_httpx2(config, asynchronous=False, transport=transport)


def _openai_async_http_client(config: GatewayConfig, transport: Any = None) -> Any:
    return _bounded_httpx2(config, asynchronous=True, transport=transport)


def openai_client(config: GatewayConfig, *, httpx_transport: Any = None) -> Any:
    """Construct an official synchronous OpenAI client pointed at this Gateway."""
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("Install aidome-gateway-sdk[openai] to use openai_client") from None
    return OpenAI(
        api_key=resolve_token(config.token_provider),
        base_url=config.base_url,
        timeout=config.timeout_seconds,
        max_retries=0,
        http_client=_openai_sync_http_client(config, httpx_transport),
    )


def async_openai_client(config: GatewayConfig, *, httpx_transport: Any = None) -> Any:
    """Construct an official async OpenAI client pointed at this Gateway."""
    try:
        from openai import AsyncOpenAI
    except ImportError:
        raise ImportError("Install aidome-gateway-sdk[openai] to use async_openai_client") from None

    return AsyncOpenAI(
        api_key=resolve_token(config.token_provider),
        base_url=config.base_url,
        timeout=config.timeout_seconds,
        max_retries=0,
        http_client=_openai_async_http_client(config, httpx_transport),
    )


def anthropic_client(config: GatewayConfig, *, httpx_transport: Any = None) -> Any:
    """Construct an official synchronous Anthropic Messages client for the Gateway."""
    try:
        from anthropic import Anthropic
    except ImportError:
        raise ImportError("Install aidome-gateway-sdk[anthropic] to use anthropic_client") from None
    gateway_root = config.base_url.removesuffix("/v1")
    http_client = _bounded_httpx2(config, asynchronous=False, transport=httpx_transport)
    return Anthropic(
        auth_token=resolve_token(config.token_provider),
        base_url=gateway_root,
        timeout=config.timeout_seconds,
        max_retries=0,
        default_headers={"anthropic-version": "2023-06-01"},
        http_client=http_client,
    )


def async_anthropic_client(config: GatewayConfig, *, httpx_transport: Any = None) -> Any:
    """Construct the official async Anthropic client; token is refreshed per request."""
    try:
        from anthropic import AsyncAnthropic
    except ImportError:
        raise ImportError(
            "Install aidome-gateway-sdk[anthropic] to use async_anthropic_client"
        ) from None
    gateway_root = config.base_url.removesuffix("/v1")
    http_client = _bounded_httpx2(config, asynchronous=True, transport=httpx_transport)
    return AsyncAnthropic(
        auth_token=resolve_token(config.token_provider),
        base_url=gateway_root,
        timeout=config.timeout_seconds,
        max_retries=0,
        default_headers={"anthropic-version": "2023-06-01"},
        http_client=http_client,
    )
