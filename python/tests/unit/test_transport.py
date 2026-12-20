from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from aidome_gateway import (
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    GatewayClient,
    GatewayConfig,
    IndeterminateOutcomeError,
    MCPConfig,
    NotFoundError,
    PolicyDeniedError,
    ProtocolError,
    RateLimitError,
    RetryPolicy,
    ServerError,
    TransportError,
    UnexpectedRedirectError,
    ValidationError,
)
from aidome_gateway.transport import build_url


def _config(token: str = "fixture-token", **kwargs: object) -> GatewayConfig:
    return GatewayConfig("https://gateway.example.test/prefix/v1", lambda: token, **kwargs)


def test_config_rejects_wrong_scheme_path_and_credentials() -> None:
    with pytest.raises(ValidationError, match="HTTP is permitted"):
        GatewayConfig("http://gateway.example.test/v1", lambda: "x")
    with pytest.raises(ValidationError, match="exactly one"):
        GatewayConfig("https://gateway.example.test/v1/v1", lambda: "x")
    invalid_credentials = "user:pass"  # pragma: allowlist secret -- deliberate invalid URL fixture
    with pytest.raises(ValidationError, match="credentials"):
        GatewayConfig(f"https://{invalid_credentials}@gateway.example.test/v1", lambda: "x")
    with pytest.raises(ValidationError, match="loopback"):
        MCPConfig("http://gateway.example.test", lambda: "x", allow_insecure_loopback=True)


def test_loopback_cleartext_is_explicit_and_url_joining_encodes_one_segment() -> None:
    config = GatewayConfig(
        "http://127.0.0.1:8080/gateway/v1",
        lambda: "x",
        allow_insecure_loopback=True,
        verify_tls=False,
    )
    assert build_url(config.base_url, "models", "openrouter/vendor/model-v2") == (
        "http://127.0.0.1:8080/gateway/v1/models/openrouter%2Fvendor%2Fmodel-v2"
    )


def test_model_list_and_nested_model_retrieval_keep_exact_id() -> None:
    calls: list[tuple[str, bytes, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.raw_path, request.headers["authorization"]))
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {
                            "id": "openrouter/vendor/model-v2",
                            "owned_by": "vendor",
                            "private_key": "hidden",  # pragma: allowlist secret
                        }
                    ],
                },
            )
        return httpx.Response(
            200, json={"id": "openrouter/vendor/model-v2", "object": "model", "owned_by": "vendor"}
        )

    with GatewayClient(_config(), transport=httpx.MockTransport(handler)) as client:
        models = client.list_models()
        model = client.get_model("openrouter/vendor/model-v2")
    assert models.data[0].id == "openrouter/vendor/model-v2"
    assert "private_key" not in models.data[0].extra
    assert model.id == "openrouter/vendor/model-v2"
    assert calls == [
        ("GET", b"/prefix/v1/models", "Bearer fixture-token"),
        ("GET", b"/prefix/v1/models/openrouter%2Fvendor%2Fmodel-v2", "Bearer fixture-token"),
    ]


def test_model_path_traversal_is_rejected_before_transport() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"id": "fixture"})

    with GatewayClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValidationError):
            client.get_model("../admin")
    assert calls == 0


def test_bad_token_is_redacted_and_fails_before_transport() -> None:
    seen = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal seen
        seen += 1
        return httpx.Response(200, json={"object": "list", "data": []})

    with GatewayClient(
        GatewayConfig("https://gateway.example.test/v1", lambda: " bad "),
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(AuthenticationError) as caught:
            client.list_models()
    assert seen == 0
    assert "bad" not in str(caught.value)
    assert "bad" not in repr(caught.value)


def test_client_instances_do_not_share_credentials() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        return httpx.Response(200, json={"object": "list", "data": []})

    transport = httpx.MockTransport(handler)
    clients = [
        GatewayClient(_config("token-a"), transport=transport),
        GatewayClient(_config("token-b"), transport=transport),
    ]
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(lambda client: client.list_models(), clients))
    finally:
        for client in clients:
            client.close()
    assert sorted(seen) == ["Bearer token-a", "Bearer token-b"]


def test_unknown_model_is_a_gateway_404_without_fallback() -> None:
    calls: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.raw_path)
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    config = _config(
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0, max_delay_seconds=0)
    )
    with GatewayClient(config, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(NotFoundError):
            client.get_model("openrouter/vendor/missing")
    assert calls == [b"/prefix/v1/models/openrouter%2Fvendor%2Fmissing"]


@pytest.mark.parametrize("status", [401, 403])
def test_auth_denials_are_never_retried_with_retry_policy(status: int) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, json={"error": {"code": "denied"}})

    config = _config(
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0, max_delay_seconds=0)
    )
    with GatewayClient(config, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises((AuthenticationError, ForbiddenError)):
            client.list_models()
    assert calls == 1


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (401, AuthenticationError),
        (403, ForbiddenError),
        (404, NotFoundError),
        (409, ConflictError),
        (422, ValidationError),
        (429, RateLimitError),
        (503, ServerError),
    ],
)
def test_http_errors_never_include_response_body(
    status: int, error_type: type[Exception], caplog: pytest.LogCaptureFixture
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={"error": {"code": "private_detail", "message": "secret body text"}},
            headers={"x-request-id": "req-123"},
        )

    with GatewayClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(error_type) as caught:
            client.list_models()
    assert "secret body text" not in str(caught.value)
    assert "secret body text" not in repr(caught.value)
    assert "secret body text" not in caplog.text
    assert getattr(caught.value, "request_id", None) == "req-123"


def test_source_shaped_policy_denial_is_typed_without_returning_gateway_text() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"error": {"code": "policy_blocked", "message": "synthetic secret"}},
        )

    with GatewayClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PolicyDeniedError) as caught:
            client.list_models()
    assert caught.value.code == "policy_blocked"
    assert "synthetic secret" not in str(caught.value)
    assert "synthetic secret" not in repr(caught.value)


def test_closed_client_returns_safe_sdk_error() -> None:
    client = GatewayClient(_config(), transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    client.close()
    client.close()
    with pytest.raises(TransportError, match="client is closed"):
        client.list_models()


def test_malformed_content_type_and_oversized_response_fail_closed() -> None:
    for response in (
        httpx.Response(200, text="not-json", headers={"content-type": "text/plain"}),
        httpx.Response(200, content=b"{broken", headers={"content-type": "application/json"}),
        httpx.Response(
            200,
            content=b'{"object":"list","data":[]}',
            headers={"content-type": "application/json"},
        ),
    ):
        max_size = 5 if len(response.content) > 5 else 1024

        def handler(_: httpx.Request, response: httpx.Response = response) -> httpx.Response:
            return response

        with GatewayClient(
            _config(max_response_bytes=max_size), transport=httpx.MockTransport(handler)
        ) as client:
            with pytest.raises(ProtocolError):
                client.list_models()


def test_redirect_is_not_followed_or_forwarded_to_another_origin() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"location": "https://outside.example/steal"})

    with GatewayClient(_config(), transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnexpectedRedirectError):
            client.list_models()
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == "Bearer fixture-token"


def test_get_retry_is_opt_in_but_post_is_never_replayed() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"error": {"code": "busy"}})
        return httpx.Response(200, json={"object": "list", "data": []})

    config = _config(
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0, max_delay_seconds=0)
    )
    with GatewayClient(config, transport=httpx.MockTransport(handler)) as client:
        assert client.list_models().data == ()
    assert calls == 2

    calls = 0

    def timeout(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("secret timeout detail")

    from aidome_gateway.transport import JSONTransport

    transport = JSONTransport(
        MCPConfig(
            "https://gateway.example.test",
            lambda: "fixture-token",
            retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0, max_delay_seconds=0),
        ),
        transport=httpx.MockTransport(timeout),
    )
    try:
        with pytest.raises(IndeterminateOutcomeError) as caught:
            transport.request(
                "POST", "https://gateway.example.test/api", body={"method": "tools/call"}
            )
    finally:
        transport.close()
    assert calls == 1
    assert "secret timeout detail" not in str(caught.value)
