"""Bounded JSON transport for Gateway metadata and MCP calls."""

from __future__ import annotations

import asyncio
import email.utils
import json
import random
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from .auth import resolve_token
from .config import GatewayConfig, MCPConfig
from .errors import (
    GatewayTimeoutError,
    IndeterminateOutcomeError,
    ProtocolError,
    TransportError,
    UnexpectedRedirectError,
    error_for_http_response,
)

TransportConfig = GatewayConfig | MCPConfig


def build_url(base_url: str, *segments: str) -> str:
    """Append path segments while preserving any configured deployment prefix."""
    parsed = urlsplit(base_url)
    path = parsed.path.rstrip("/")
    encoded = "/".join(quote(segment, safe="") for segment in segments)
    return urlunsplit((parsed.scheme, parsed.netloc, f"{path}/{encoded}", "", ""))


def _request_id(headers: Mapping[str, str]) -> str | None:
    lowered = {key.lower(): value for key, value in headers.items()}
    return lowered.get("x-aidome-request-id") or lowered.get("x-request-id")


def _retry_after(headers: Mapping[str, str], max_delay: float) -> float | None:
    lowered = {key.lower(): value for key, value in headers.items()}
    raw = lowered.get("retry-after")
    if not raw:
        return None
    try:
        return min(max(0.0, float(raw)), max_delay)
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            seconds = (parsed - datetime.now(UTC)).total_seconds()
            return min(max(0.0, seconds), max_delay)
        except (TypeError, ValueError, OverflowError):
            return None


def _delay(
    config: TransportConfig, attempt: int, headers: Mapping[str, str] | None = None
) -> float:
    policy = config.retry_policy
    if headers is not None:
        retry_after = _retry_after(headers, policy.max_delay_seconds)
        if retry_after is not None:
            return retry_after
    raw = min(policy.base_delay_seconds * (2**attempt), policy.max_delay_seconds)
    return random.uniform(raw / 2, raw) if raw else 0.0


def _read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    content_length = response.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > max_bytes:
                raise ProtocolError(
                    "Gateway response exceeded the configured size limit", code="response_too_large"
                )
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ProtocolError(
                "Gateway response exceeded the configured size limit", code="response_too_large"
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_limited_async(response: httpx.Response, max_bytes: int) -> bytes:
    content_length = response.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > max_bytes:
                raise ProtocolError(
                    "Gateway response exceeded the configured size limit", code="response_too_large"
                )
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ProtocolError(
                "Gateway response exceeded the configured size limit", code="response_too_large"
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _decode_json(content: bytes, headers: Mapping[str, str]) -> Any:
    lowered = {key.lower(): value for key, value in headers.items()}
    content_type = lowered.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json" and not content_type.endswith("+json"):
        raise ProtocolError("Gateway returned a non-JSON response", code="unexpected_content_type")
    try:
        return json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProtocolError("Gateway returned malformed JSON", code="malformed_json") from None


def _response_body_for_error(content: bytes, headers: Mapping[str, str]) -> object:
    lowered = {key.lower(): value for key, value in headers.items()}
    content_type = lowered.get("content-type", "").lower()
    if "json" not in content_type:
        return None
    try:
        parsed = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed


def _raise_http_error(
    status_code: int, content: bytes, headers: Mapping[str, str], config: TransportConfig
) -> None:
    body = _response_body_for_error(content, headers)
    raise error_for_http_response(
        status_code,
        body,
        request_id=_request_id(headers),
        retry_after=_retry_after(headers, config.retry_policy.max_delay_seconds),
    )


class JSONTransport:
    """Sync JSON transport. It never follows redirects or retries a POST."""

    def __init__(
        self, config: TransportConfig, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.config = config
        self._closed = False
        underlying = transport or httpx.HTTPTransport(verify=config.verify_tls)
        self._client = httpx.Client(
            transport=underlying,
            timeout=config.timeout_seconds,
            follow_redirects=False,
            headers={"Accept-Encoding": "identity"},
            limits=httpx.Limits(
                max_connections=config.max_concurrency,
                max_keepalive_connections=min(20, config.max_concurrency),
            ),
        )

    def request(
        self, method: str, url: str, *, body: object | None = None, request_id: str | None = None
    ) -> Any:
        if self._closed:
            raise TransportError("Gateway client is closed")
        method = method.upper()
        if method not in {"GET", "POST"}:
            raise ProtocolError("SDK transport only permits GET and POST")
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {resolve_token(self.config.token_provider)}",
            "User-Agent": "aidome-gateway-sdk/0.2.0-dev",
        }
        if request_id:
            headers["X-Request-ID"] = request_id
        if body is not None:
            headers["Content-Type"] = "application/json"

        attempts = self.config.retry_policy.max_attempts if method == "GET" else 1
        for attempt in range(attempts):
            try:
                with self._client.stream(method, url, headers=headers, json=body) as response:
                    if 300 <= response.status_code < 400:
                        raise UnexpectedRedirectError(
                            "Gateway redirect was not followed", status_code=response.status_code
                        )
                    if (
                        method == "GET"
                        and response.status_code in {429, 500, 502, 503, 504}
                        and attempt + 1 < attempts
                    ):
                        delay = _delay(self.config, attempt, response.headers)
                        time.sleep(delay)
                        continue
                    content = _read_limited(response, self.config.max_response_bytes)
                    if not 200 <= response.status_code < 300:
                        _raise_http_error(
                            response.status_code, content, response.headers, self.config
                        )
                    return _decode_json(content, response.headers)
            except httpx.TimeoutException:
                if method == "GET" and attempt + 1 < attempts:
                    time.sleep(_delay(self.config, attempt))
                    continue
                if method == "POST":
                    raise IndeterminateOutcomeError(
                        "Gateway POST timed out after dispatch", request_id=request_id
                    ) from None
                raise GatewayTimeoutError("Gateway request timed out") from None
            except httpx.RequestError:
                if method == "GET" and attempt + 1 < attempts:
                    time.sleep(_delay(self.config, attempt))
                    continue
                if method == "POST":
                    raise IndeterminateOutcomeError(
                        "Gateway POST outcome is unknown after transport failure",
                        request_id=request_id,
                    ) from None
                raise TransportError("Gateway transport failed") from None
        raise TransportError("Gateway GET retry budget was exhausted")

    def stream_json(self, url: str, body: object) -> Iterator[Any]:
        """Yield JSON SSE events from one POST; closing the iterator cancels the request."""
        if self._closed:
            raise TransportError("Gateway client is closed")
        headers = {
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {resolve_token(self.config.token_provider)}",
            "Content-Type": "application/json",
            "User-Agent": "aidome-gateway-sdk/0.2.0-dev",
        }
        total = 0
        try:
            with self._client.stream("POST", url, headers=headers, json=body) as response:
                if 300 <= response.status_code < 400:
                    raise UnexpectedRedirectError(
                        "Gateway redirect was not followed", status_code=response.status_code
                    )
                if not 200 <= response.status_code < 300:
                    content = _read_limited(response, self.config.max_response_bytes)
                    _raise_http_error(response.status_code, content, response.headers, self.config)
                if "text/event-stream" not in response.headers.get("content-type", "").lower():
                    raise ProtocolError(
                        "Gateway returned a non-streaming response", code="unexpected_content_type"
                    )
                data_lines: list[str] = []
                for line in response.iter_lines():
                    total += len(line.encode("utf-8")) + 1
                    if total > self.config.max_response_bytes:
                        raise ProtocolError(
                            "Gateway response exceeded the configured size limit",
                            code="response_too_large",
                        )
                    if not line:
                        if data_lines:
                            data = "\n".join(data_lines)
                            data_lines.clear()
                            if data == "[DONE]":
                                return
                            try:
                                yield json.loads(data)
                            except json.JSONDecodeError:
                                raise ProtocolError(
                                    "Gateway returned malformed SSE JSON", code="malformed_json"
                                ) from None
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
        except httpx.TimeoutException:
            raise GatewayTimeoutError("Gateway stream timed out") from None
        except httpx.RequestError:
            raise TransportError("Gateway stream transport failed") from None

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._client.close()

    def __enter__(self) -> JSONTransport:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class AsyncJSONTransport:
    """Async JSON transport with cancellation propagation and no POST replay."""

    def __init__(
        self, config: TransportConfig, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.config = config
        self._closed = False
        underlying = transport or httpx.AsyncHTTPTransport(verify=config.verify_tls)
        self._client = httpx.AsyncClient(
            transport=underlying,
            timeout=config.timeout_seconds,
            follow_redirects=False,
            headers={"Accept-Encoding": "identity"},
            limits=httpx.Limits(
                max_connections=config.max_concurrency,
                max_keepalive_connections=min(20, config.max_concurrency),
            ),
        )

    async def request(
        self, method: str, url: str, *, body: object | None = None, request_id: str | None = None
    ) -> Any:
        if self._closed:
            raise TransportError("Gateway client is closed")
        method = method.upper()
        if method not in {"GET", "POST"}:
            raise ProtocolError("SDK transport only permits GET and POST")
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {resolve_token(self.config.token_provider)}",
            "User-Agent": "aidome-gateway-sdk/0.2.0-dev",
        }
        if request_id:
            headers["X-Request-ID"] = request_id
        if body is not None:
            headers["Content-Type"] = "application/json"

        attempts = self.config.retry_policy.max_attempts if method == "GET" else 1
        for attempt in range(attempts):
            try:
                async with self._client.stream(method, url, headers=headers, json=body) as response:
                    if 300 <= response.status_code < 400:
                        raise UnexpectedRedirectError(
                            "Gateway redirect was not followed", status_code=response.status_code
                        )
                    if (
                        method == "GET"
                        and response.status_code in {429, 500, 502, 503, 504}
                        and attempt + 1 < attempts
                    ):
                        await asyncio.sleep(_delay(self.config, attempt, response.headers))
                        continue
                    content = await _read_limited_async(response, self.config.max_response_bytes)
                    if not 200 <= response.status_code < 300:
                        _raise_http_error(
                            response.status_code, content, response.headers, self.config
                        )
                    return _decode_json(content, response.headers)
            except httpx.TimeoutException:
                if method == "GET" and attempt + 1 < attempts:
                    await asyncio.sleep(_delay(self.config, attempt))
                    continue
                if method == "POST":
                    raise IndeterminateOutcomeError(
                        "Gateway POST timed out after dispatch", request_id=request_id
                    ) from None
                raise GatewayTimeoutError("Gateway request timed out") from None
            except httpx.RequestError:
                if method == "GET" and attempt + 1 < attempts:
                    await asyncio.sleep(_delay(self.config, attempt))
                    continue
                if method == "POST":
                    raise IndeterminateOutcomeError(
                        "Gateway POST outcome is unknown after transport failure",
                        request_id=request_id,
                    ) from None
                raise TransportError("Gateway transport failed") from None
        raise TransportError("Gateway GET retry budget was exhausted")

    async def stream_json(self, url: str, body: object) -> AsyncIterator[Any]:
        """Yield JSON SSE events from one POST; closing the iterator cancels the request."""
        if self._closed:
            raise TransportError("Gateway client is closed")
        headers = {
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {resolve_token(self.config.token_provider)}",
            "Content-Type": "application/json",
            "User-Agent": "aidome-gateway-sdk/0.2.0-dev",
        }
        total = 0
        try:
            async with self._client.stream("POST", url, headers=headers, json=body) as response:
                if 300 <= response.status_code < 400:
                    raise UnexpectedRedirectError(
                        "Gateway redirect was not followed", status_code=response.status_code
                    )
                if not 200 <= response.status_code < 300:
                    content = await _read_limited_async(response, self.config.max_response_bytes)
                    _raise_http_error(response.status_code, content, response.headers, self.config)
                if "text/event-stream" not in response.headers.get("content-type", "").lower():
                    raise ProtocolError(
                        "Gateway returned a non-streaming response", code="unexpected_content_type"
                    )
                data_lines: list[str] = []
                async for line in response.aiter_lines():
                    total += len(line.encode("utf-8")) + 1
                    if total > self.config.max_response_bytes:
                        raise ProtocolError(
                            "Gateway response exceeded the configured size limit",
                            code="response_too_large",
                        )
                    if not line:
                        if data_lines:
                            data = "\n".join(data_lines)
                            data_lines.clear()
                            if data == "[DONE]":
                                return
                            try:
                                yield json.loads(data)
                            except json.JSONDecodeError:
                                raise ProtocolError(
                                    "Gateway returned malformed SSE JSON", code="malformed_json"
                                ) from None
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
        except httpx.TimeoutException:
            raise GatewayTimeoutError("Gateway stream timed out") from None
        except httpx.RequestError:
            raise TransportError("Gateway stream transport failed") from None

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            await self._client.aclose()

    async def __aenter__(self) -> AsyncJSONTransport:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class _LimitedSyncStream(httpx.SyncByteStream):
    def __init__(self, response: httpx.Response, limit: int) -> None:
        self._response = response
        self._limit = limit

    def __iter__(self) -> Iterator[bytes]:
        total = 0
        for chunk in self._response.iter_bytes():
            total += len(chunk)
            if total > self._limit:
                raise ProtocolError(
                    "Gateway response exceeded the configured size limit", code="response_too_large"
                )
            yield chunk

    def close(self) -> None:
        self._response.close()


class _LimitedAsyncStream(httpx.AsyncByteStream):
    def __init__(self, response: httpx.Response, limit: int) -> None:
        self._response = response
        self._limit = limit

    async def __aiter__(self) -> AsyncIterator[bytes]:
        total = 0
        async for chunk in self._response.aiter_bytes():
            total += len(chunk)
            if total > self._limit:
                raise ProtocolError(
                    "Gateway response exceeded the configured size limit", code="response_too_large"
                )
            yield chunk

    async def aclose(self) -> None:
        await self._response.aclose()


class BoundedHTTPXTransport(httpx.BaseTransport):
    """Wrap a native SDK transport so streamed and buffered responses are bounded."""

    def __init__(self, transport: httpx.BaseTransport, max_response_bytes: int) -> None:
        self._transport = transport
        self._limit = max_response_bytes

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self._transport.handle_request(request)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=_LimitedSyncStream(response, self._limit),
            extensions=response.extensions,
            request=request,
        )

    def close(self) -> None:
        self._transport.close()


class BoundedAsyncHTTPXTransport(httpx.AsyncBaseTransport):
    """Async variant of :class:`BoundedHTTPXTransport`."""

    def __init__(self, transport: httpx.AsyncBaseTransport, max_response_bytes: int) -> None:
        self._transport = transport
        self._limit = max_response_bytes

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._transport.handle_async_request(request)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=_LimitedAsyncStream(response, self._limit),
            extensions=response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        await self._transport.aclose()
