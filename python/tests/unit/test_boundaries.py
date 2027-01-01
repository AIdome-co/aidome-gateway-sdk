"""Behavior of the URL, JSON, size-limit, streaming, retry, and redaction boundaries."""

from __future__ import annotations

import asyncio
import gzip
import json
from collections.abc import AsyncIterator, Callable, Iterator

import httpx
import httpx2
import pytest

from aidome_gateway import GatewayConfig, MCPClient, MCPConfig, RetryPolicy
from aidome_gateway.errors import (
    ForbiddenError,
    GatewayError,
    GatewayTimeoutError,
    IndeterminateOutcomeError,
    PolicyDeniedError,
    ProtocolError,
    ServerError,
    TransportError,
    ValidationError,
)
from aidome_gateway.inference import _bounded_httpx2
from aidome_gateway.transport import (
    AsyncJSONTransport,
    BoundedAsyncHTTPXTransport,
    BoundedHTTPXTransport,
    JSONTransport,
)

TARGET = "https://gateway.example.test/resource"
JSON = {"content-type": "application/json"}
SSE = {"content-type": "text/event-stream"}
TOO_LARGE = "Gateway response exceeded the configured size limit"
Handler = Callable[[httpx.Request], httpx.Response]


def _base_url(value: str, **options: object) -> str:
    return GatewayConfig(value, lambda: "fixture-token", **options).base_url  # type: ignore[arg-type]


def _config(**options: object) -> MCPConfig:
    return MCPConfig("https://gateway.example.test", lambda: "fixture-token", **options)  # type: ignore[arg-type]


def _request(
    handler: Handler, *, asynchronous: bool, method: str = "GET", **options: object
) -> object:
    config = _config(**options)
    if not asynchronous:
        with JSONTransport(config, transport=httpx.MockTransport(handler)) as client:
            return client.request(method, TARGET)

    async def run() -> object:
        async with AsyncJSONTransport(config, transport=httpx.MockTransport(handler)) as client:
            return await client.request(method, TARGET)

    return asyncio.run(run())


def _stream(handler: Handler, *, asynchronous: bool, **options: object) -> list[object]:
    config = _config(**options)
    if not asynchronous:
        with JSONTransport(config, transport=httpx.MockTransport(handler)) as client:
            return list(client.stream_json(TARGET, {}))

    async def run() -> list[object]:
        async with AsyncJSONTransport(config, transport=httpx.MockTransport(handler)) as client:
            return [event async for event in client.stream_json(TARGET, {})]

    return asyncio.run(run())


both = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


class Chunks(httpx.SyncByteStream, httpx.AsyncByteStream):
    """A response body that records how many bytes were read and whether it was closed."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.read = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.read += len(chunk)
            yield chunk

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self:
            yield chunk

    def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True


# Base URLs


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("  https://gateway.example.test/v1 \r\n", "https://gateway.example.test/v1"),
        ("HTTPS://Gateway.Example.Test:443/v1", "https://Gateway.Example.Test:443/v1"),
        ("https://gateway.example.test:8443/a/v1//", "https://gateway.example.test:8443/a/v1"),
        ("https://gateway.example.test/v1?", "https://gateway.example.test/v1"),
        ("https://gateway.example.test/v1#", "https://gateway.example.test/v1"),
        ("https://gateway.example.test//v1", "https://gateway.example.test//v1"),
        ("https://gateway.example.test/a b/v1", "https://gateway.example.test/a b/v1"),
        ("https://gateway.example.test/é/v1", "https://gateway.example.test/é/v1"),
        ("https://gateway.example.test/%C3%A9/v1", "https://gateway.example.test/%C3%A9/v1"),
        ("https://gateway.example.test/a%2Fb/v1", "https://gateway.example.test/a%2Fb/v1"),
        ("https://gateway.example.test/a%25b/v1", "https://gateway.example.test/a%25b/v1"),
        ("https://gateway.example.test/a%25zz/v1", "https://gateway.example.test/a%25zz/v1"),
        ("https://gateway.example.test/a%252Fb/v1", "https://gateway.example.test/a%252Fb/v1"),
        (f"https://{'a' * 63}.test/v1", f"https://{'a' * 63}.test/v1"),
        ("https://gateway.example.test./v1", "https://gateway.example.test./v1"),
        ("https://my_gateway.example.test/v1", "https://my_gateway.example.test/v1"),
        ("https://bücher.example.test/v1", "https://bücher.example.test/v1"),
        ("https://[2001:db8::1]:8443/v1", "https://[2001:db8::1]:8443/v1"),
    ],
)
def test_accepted_base_urls(value: str, expected: str) -> None:
    assert _base_url(value) == expected


BACKSLASH = "Gateway base URL must not contain backslashes"
CONTROL = "Gateway base URL must not contain control characters"
TRAVERSAL = "Gateway base URL path must not contain traversal segments"
ENCODING = "Gateway base URL path encoding is invalid"
INVALID = "Gateway base URL is invalid"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("https://gateway.example.test/a\\b/v1", BACKSLASH),
        ("https://gateway.example.test\\@other.example.test/v1", BACKSLASH),
        ("https://gateway.example.test/a%5Cb/v1", BACKSLASH),
        ("https://gateway.example.test/a%255cb/v1", BACKSLASH),
        ("https://gateway.exa\tmple.test/v1", CONTROL),
        ("https://gateway.example.test/a\nb/v1", CONTROL),
        ("https://gateway.example.test/a\x00b/v1", CONTROL),
        ("https://gateway.example.test/a\x7fb/v1", CONTROL),
        ("\x1fhttps://gateway.example.test/v1", CONTROL),
        ("https://gateway.example.test/%252e%252e/v1", TRAVERSAL),
        ("https://gateway.example.test/%25252e%2525252e/v1", TRAVERSAL),
        ("https://gateway.example.test/a%252F%2e.%252Fb/v1", TRAVERSAL),
        ("https://gateway.example.test/%25zz%252F%252e%252e/v1", TRAVERSAL),
        ("https://gateway.example.test/a%zz/v1", ENCODING),
        ("https://gateway.example.test/a%/v1", ENCODING),
        ("https://gateway.example.test/%ff/v1", ENCODING),
        ("https://a..b/v1", INVALID),
        ("https://.a.test/v1", INVALID),
        ("https://a.test../v1", INVALID),
        (f"https://{'a' * 64}.test/v1", INVALID),
    ],
)
def test_ambiguous_base_urls_are_refused(value: str, message: str) -> None:
    with pytest.raises(ValidationError) as caught:
        _base_url(value)
    assert str(caught.value) == message


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "A Gateway base URL is required"),
        (" \n", "A Gateway base URL is required"),
        ("https://[::1/v1", "Gateway base URL is invalid"),
        ("https://gateway.example.test:99999/v1", "Gateway base URL is invalid"),
        ("ftp://gateway.example.test/v1", "Gateway base URL must be an absolute HTTP(S) URL"),
        ("gateway.example.test/v1", "Gateway base URL must be an absolute HTTP(S) URL"),
        ("https:gateway.example.test/v1", "Gateway base URL must be an absolute HTTP(S) URL"),
        ("https:///gateway.example.test/v1", "Gateway base URL must be an absolute HTTP(S) URL"),
        ("https://user@gateway.example.test/v1", "Gateway base URL must not include credentials"),
        ("https://@gateway.example.test/v1", "Gateway base URL must not include credentials"),
        (
            "https://gateway.example.test/v1?a=b",
            "Gateway base URL must not include a query or fragment",
        ),
        (
            "https://gateway.example.test/v1#a",
            "Gateway base URL must not include a query or fragment",
        ),
        (
            "http://gateway.example.test/v1",
            "HTTP is permitted only for explicitly enabled loopback fixtures",
        ),
        (
            "https://gateway.example.test/../v1",
            "Gateway base URL path must not contain traversal segments",
        ),
        (
            "https://gateway.example.test/%2e%2e/v1",
            "Gateway base URL path must not contain traversal segments",
        ),
        (
            "https://gateway.example.test/a%2F..%2Fb/v1",
            "Gateway base URL path must not contain traversal segments",
        ),
        (
            "https://gateway.example.test/v1/v1",
            "Inference base URL must contain exactly one /v1 suffix",
        ),
        ("https://gateway.example.test/v2", "Inference base URL must end in /v1"),
    ],
)
def test_rejected_base_urls(value: str, message: str) -> None:
    with pytest.raises(ValidationError) as caught:
        _base_url(value)
    assert str(caught.value) == message


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "127.0.0.1", "127.0.0.2", "[::1]"])
def test_loopback_http_needs_the_explicit_option(host: str) -> None:
    value = f"http://{host}:8080/v1"
    assert _base_url(value, allow_insecure_loopback=True) == value
    with pytest.raises(ValidationError, match="HTTP is permitted only"):
        _base_url(value)


@pytest.mark.parametrize("host", ["x.localhost", "localhost.", "127.1", "gateway.example.test"])
def test_loopback_option_does_not_cover_other_hosts(host: str) -> None:
    with pytest.raises(ValidationError, match="HTTP is permitted only"):
        _base_url(f"http://{host}/v1", allow_insecure_loopback=True)


def test_disabled_tls_verification_is_checked_before_the_path() -> None:
    with pytest.raises(ValidationError, match="TLS verification can be disabled only"):
        _base_url("https://gateway.example.test/../v1", verify_tls=False)


# JSON decoding


@both
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b'{"a":1,"a":2}', {"a": 2}),
        (b"[1e999]", [float("inf")]),
        (b"\xef\xbb\xbf{}", {}),
        ("é".encode().join([b'"', b'"']), "é"),
        (b'"\\ud800"', "\ud800"),
        (b"null", None),
    ],
)
def test_lenient_json_is_decoded(content: bytes, expected: object, asynchronous: bool) -> None:
    result = _request(
        lambda _: httpx.Response(200, headers=JSON, content=content), asynchronous=asynchronous
    )
    assert result == expected


@both
def test_deeply_nested_json_is_decoded(asynchronous: bool) -> None:
    depth = 200
    result = _request(
        lambda _: httpx.Response(200, headers=JSON, content=b"[" * depth + b"]" * depth),
        asynchronous=asynchronous,
    )
    for _ in range(depth - 1):
        assert isinstance(result, list)
        result = result[0]
    assert result == []


@both
@pytest.mark.parametrize(
    "content",
    [b"", b"{", b'"\xff"', b"{} x", b"[" * 200_000 + b"]" * 200_000, b"9" * 5000],
    ids=["empty", "unfinished", "not-utf-8", "trailing-text", "extreme-nesting", "long-integer"],
)
def test_malformed_json_is_a_protocol_error(content: bytes, asynchronous: bool) -> None:
    with pytest.raises(ProtocolError) as caught:
        _request(
            lambda _: httpx.Response(200, headers=JSON, content=content), asynchronous=asynchronous
        )
    assert (str(caught.value), caught.value.code) == (
        "Gateway returned malformed JSON",
        "malformed_json",
    )


@both
@pytest.mark.parametrize("content_type", ["text/html", "", "application/jsonp"])
def test_other_content_types_are_refused(content_type: str, asynchronous: bool) -> None:
    with pytest.raises(ProtocolError) as caught:
        _request(
            lambda _: httpx.Response(200, headers={"content-type": content_type}, content=b"{}"),
            asynchronous=asynchronous,
        )
    assert caught.value.code == "unexpected_content_type"


# Size limits


@both
@pytest.mark.parametrize("status", [200, 500])
def test_size_limit_is_inclusive(status: int, asynchronous: bool) -> None:
    def respond(size: int) -> object:
        body = Chunks(*[b"1"] * size)
        return _request(
            lambda _: httpx.Response(status, headers=JSON, stream=body),
            asynchronous=asynchronous,
            max_response_bytes=10,
        )

    if status == 200:
        assert respond(10) == 1111111111
    else:
        with pytest.raises(ServerError):
            respond(10)
    with pytest.raises(ProtocolError) as caught:
        respond(11)
    assert (str(caught.value), caught.value.code) == (TOO_LARGE, "response_too_large")


@both
def test_declared_length_over_the_limit_is_refused_before_reading(asynchronous: bool) -> None:
    body = Chunks(b"1" * 11)
    with pytest.raises(ProtocolError) as caught:
        _request(
            lambda _: httpx.Response(200, headers={**JSON, "content-length": "11"}, stream=body),
            asynchronous=asynchronous,
            max_response_bytes=10,
        )
    assert caught.value.code == "response_too_large"
    assert (body.read, body.closed) == (0, True)


@both
def test_unreadable_declared_length_falls_back_to_counting(asynchronous: bool) -> None:
    result = _request(
        lambda _: httpx.Response(200, headers={**JSON, "content-length": "x"}, stream=Chunks(b"1")),
        asynchronous=asynchronous,
        max_response_bytes=10,
    )
    assert result == 1


# Event streams


@both
def test_stream_events_survive_any_chunking(asynchronous: bool) -> None:
    text = ': note\r\nevent: x\r\ndata: {"a":\r\ndata: "é"}\r\n\r\n\n\ndata:2\n\ndata: [DONE]\n\n'
    body = Chunks(*[bytes([value]) for value in text.encode()])
    events = _stream(
        lambda _: httpx.Response(200, headers=SSE, stream=body), asynchronous=asynchronous
    )
    assert events == [{"a": "é"}, 2]
    assert body.closed


@both
def test_stream_stops_at_done_and_ignores_an_unfinished_event(asynchronous: bool) -> None:
    for text, expected in (("data: 1\n\ndata: [DONE]\n\ndata: 2\n\n", [1]), ("data: 1", [])):
        content = text.encode()
        events = _stream(
            lambda _, content=content: httpx.Response(200, headers=SSE, content=content),
            asynchronous=asynchronous,
        )
        assert events == expected


@both
def test_stream_limit_is_inclusive(asynchronous: bool) -> None:
    content = 'data: "é"\n\n'.encode()
    for limit in (len(content), len(content) - 1):

        def read(limit: int = limit) -> list[object]:
            return _stream(
                lambda _: httpx.Response(200, headers=SSE, stream=Chunks(content)),
                asynchronous=asynchronous,
                max_response_bytes=limit,
            )

        if limit == len(content):
            assert read() == ["é"]
        else:
            with pytest.raises(ProtocolError):
                read()


@both
def test_stream_decodes_the_declared_charset_and_compression(asynchronous: bool) -> None:
    headers = {"content-type": "text/event-stream; charset=latin-1", "content-encoding": "gzip"}
    content = gzip.compress(b'data: "\xe9"\n\n')
    events = _stream(
        lambda _: httpx.Response(200, headers=headers, stream=Chunks(content)),
        asynchronous=asynchronous,
    )
    assert events == ["é"]


@both
@pytest.mark.parametrize("part", [b"data: 1\n\n", b"x" * 9], ids=["events", "unfinished-line"])
def test_stream_limit_covers_the_whole_stream(part: bytes, asynchronous: bool) -> None:
    body = Chunks(*[part] * 20)
    with pytest.raises(ProtocolError) as caught:
        _stream(
            lambda _: httpx.Response(200, headers=SSE, stream=body),
            asynchronous=asynchronous,
            max_response_bytes=50,
        )
    assert (str(caught.value), caught.value.code) == (TOO_LARGE, "response_too_large")
    assert body.read < 100
    assert body.closed


@both
@pytest.mark.parametrize(
    ("response", "error", "code"),
    [
        (httpx.Response(200, headers=SSE, content=b"data: {\n\n"), ProtocolError, "malformed_json"),
        (
            httpx.Response(200, headers=SSE, content=b"data: " + b"[" * 200_000 + b"\n\n"),
            ProtocolError,
            "malformed_json",
        ),
        (
            httpx.Response(200, headers=JSON, content=b"{}"),
            ProtocolError,
            "unexpected_content_type",
        ),
        (httpx.Response(503, headers=JSON, content=b"{"), ServerError, None),
    ],
)
def test_stream_errors(
    response: httpx.Response, error: type[GatewayError], code: str | None, asynchronous: bool
) -> None:
    copy = httpx.Response(response.status_code, headers=response.headers, content=response.content)
    with pytest.raises(error) as caught:
        _stream(lambda _: copy, asynchronous=asynchronous)
    assert caught.value.code == code


def test_closing_a_stream_early_closes_the_response() -> None:
    body = Chunks(b"data: 1\n\n", b"data: 2\n\n")
    handler = httpx.MockTransport(lambda _: httpx.Response(200, headers=SSE, stream=body))
    with JSONTransport(_config(), transport=handler) as client:
        events = client.stream_json(TARGET, {})
        assert next(events) == 1
        events.close()  # type: ignore[attr-defined]
        assert body.closed


# Errors and redaction


@both
@pytest.mark.parametrize(
    "content",
    [b"{", b"\xff", b"", b"[]", b'{"error":"fixture-secret"}', b"[" * 200_000],
    ids=["unfinished", "not-utf-8", "empty", "array", "text-error", "extreme-nesting"],
)
def test_unreadable_error_bodies_keep_the_status_error(content: bytes, asynchronous: bool) -> None:
    with pytest.raises(ForbiddenError) as caught:
        _request(
            lambda _: httpx.Response(403, headers=JSON, content=content), asynchronous=asynchronous
        )
    assert str(caught.value) == "Gateway authorization denied the request"
    assert caught.value.code is None


@both
def test_error_codes_are_kept_and_text_is_dropped(asynchronous: bool) -> None:
    body = {"error": {"code": "policy_blocked", "message": "fixture-secret"}}
    with pytest.raises(PolicyDeniedError) as caught:
        _request(
            lambda _: httpx.Response(
                403, headers={**JSON, "x-request-id": "req-1"}, content=json.dumps(body).encode()
            ),
            asynchronous=asynchronous,
        )
    assert (caught.value.code, caught.value.request_id) == ("policy_blocked", "req-1")
    assert "fixture-secret" not in f"{caught.value!s} {caught.value!r}"


# Retries

NO_DELAY = RetryPolicy(max_attempts=3, base_delay_seconds=0, max_delay_seconds=0)


def _failing(failure: int | type[httpx.RequestError], calls: list[str]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if isinstance(failure, int):
            return httpx.Response(failure, headers=JSON, content=b"{}")
        raise failure("fixture-secret", request=request)

    return handler


@both
@pytest.mark.parametrize(
    ("failure", "error", "attempts"),
    [
        (429, GatewayError, 3),
        (500, ServerError, 3),
        (502, ServerError, 3),
        (503, ServerError, 3),
        (504, ServerError, 3),
        (501, ServerError, 1),
        (403, ForbiddenError, 1),
        (httpx.ConnectError, TransportError, 3),
        (httpx.ReadTimeout, GatewayTimeoutError, 3),
    ],
)
def test_get_retries_are_bounded_and_opt_in(
    failure: int | type[httpx.RequestError],
    error: type[GatewayError],
    attempts: int,
    asynchronous: bool,
) -> None:
    calls: list[str] = []
    with pytest.raises(error) as caught:
        _request(_failing(failure, calls), asynchronous=asynchronous, retry_policy=NO_DELAY)
    assert len(calls) == attempts
    assert "fixture-secret" not in str(caught.value)

    calls.clear()
    with pytest.raises(error):
        _request(_failing(failure, calls), asynchronous=asynchronous)
    assert len(calls) == 1


@both
@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (503, ServerError),
        (httpx.ConnectError, IndeterminateOutcomeError),
        (httpx.ReadTimeout, IndeterminateOutcomeError),
    ],
)
def test_post_is_sent_once_even_with_a_retry_policy(
    failure: int | type[httpx.RequestError], error: type[GatewayError], asynchronous: bool
) -> None:
    calls: list[str] = []
    with pytest.raises(error):
        _request(
            _failing(failure, calls),
            asynchronous=asynchronous,
            method="POST",
            retry_policy=NO_DELAY,
        )
    assert calls == ["POST"]


@both
def test_malformed_success_is_not_retried(asynchronous: bool) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(200, headers=JSON, content=b"{")

    with pytest.raises(ProtocolError):
        _request(handler, asynchronous=asynchronous, retry_policy=NO_DELAY)
    assert calls == ["GET"]


def test_mcp_tool_call_is_sent_once_even_with_a_retry_policy() -> None:
    calls: list[str] = []
    handler = httpx.MockTransport(_failing(httpx.ReadTimeout, calls))
    with (
        MCPClient(_config(retry_policy=NO_DELAY), transport=handler) as client,
        pytest.raises(IndeterminateOutcomeError),
    ):
        client.tools.call("server", "tool", {})
    assert calls == ["POST"]


# Limits on the official clients' transports


@both
@pytest.mark.parametrize("status", [200, 500])
def test_native_client_responses_are_bounded(status: int, asynchronous: bool) -> None:
    config = GatewayConfig(
        "https://gateway.example.test/v1", lambda: "fixture-token", max_response_bytes=100
    )

    def respond(size: int) -> int:
        transport = httpx2.MockTransport(
            lambda _: httpx2.Response(status, headers=JSON, content=b"1" * size)
        )
        client = _bounded_httpx2(config, asynchronous=asynchronous, transport=transport)
        if not asynchronous:
            with client:
                return int(client.get(TARGET).status_code)

        async def run() -> int:
            async with client:
                return int((await client.get(TARGET)).status_code)

        return asyncio.run(run())

    assert respond(100) == status
    with pytest.raises(ProtocolError) as caught:
        respond(101)
    assert (str(caught.value), caught.value.code) == (TOO_LARGE, "response_too_large")


def test_bounded_transports_limit_the_body_and_close_it() -> None:
    for size in (10, 11):
        body = Chunks(*[b"1"] * size)
        transport = httpx.MockTransport(lambda _, body=body: httpx.Response(200, stream=body))

        def sync_get(transport: httpx.MockTransport = transport) -> bytes:
            with httpx.Client(transport=BoundedHTTPXTransport(transport, 10)) as client:
                return client.get(TARGET).content

        async def async_get(transport: httpx.MockTransport = transport) -> bytes:
            bounded = BoundedAsyncHTTPXTransport(transport, 10)
            async with httpx.AsyncClient(transport=bounded) as client:
                return (await client.get(TARGET)).content

        for get in (sync_get, lambda run=async_get: asyncio.run(run())):
            body.closed = False
            if size == 10:
                assert get() == b"1" * 10
            else:
                with pytest.raises(ProtocolError):
                    get()
            assert body.closed
