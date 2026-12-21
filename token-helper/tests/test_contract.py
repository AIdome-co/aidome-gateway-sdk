"""The helper against the shared discovery fixture in ``contracts/fixtures``."""

import io
import json
import re
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from aidome_token import cli, oidc

FIXTURE = (
    Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "client-discovery-entra.json"
)
TENANT = "3c8e5a1d-4b2f-4e6a-9d7c-1f0b2a3e4d5c"
CLIENT = "6e1f4c2a-0b5d-4e8f-9a3c-7d2b1e0f9c8a"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _App:
    def __init__(self, client_id, authority):
        self.client_id = client_id
        self.authority = authority
        self.device_scopes = None
        self.token_cache = self

    def search(self, credential_type, query=None):
        return []

    def get_accounts(self, username=None):
        return []

    def initiate_device_flow(self, scopes):
        self.device_scopes = scopes
        return {"user_code": "ABCD", "message": "enter ABCD"}

    def acquire_token_by_device_flow(self, flow):
        return {"access_token": "eyJ.fixture", "expires_in": 3599}


def test_the_fixture_signs_in_to_its_tenant_as_its_client_with_its_scope(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    body = FIXTURE.read_bytes()
    seen_urls = []
    seen_requests = []
    apps = []

    def opener(request, timeout):
        seen_urls.append(request.full_url)
        seen_requests.append(request)
        if request.full_url == "https://gateway.example.test" + cli.EXCHANGE_PATH:
            return _Response(
                json.dumps({"access_token": "aid_pat_fixture", "expires_in": 3599}).encode()
            )
        return _Response(body)

    def factory(client_id, authority):
        apps.append(_App(client_id, authority))
        return apps[-1]

    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["--server", json.loads(body)["api_base"]],
        opener=opener,
        app_factory=factory,
        stdout=out,
        stderr=err,
        find_browser=lambda: None,
    )

    assert code == 0, err.getvalue()
    assert out.getvalue() == "aid_pat_fixture"
    assert seen_urls == [
        "https://gateway.example.test/.well-known/aidome-client.json",
        "https://gateway.example.test" + cli.EXCHANGE_PATH,
    ]
    exchange_request = seen_requests[1]
    assert exchange_request.get_header("Authorization") == "Bearer eyJ.fixture"
    payload = json.loads(exchange_request.data)
    assert payload["client_name"] == "aidome-token"
    assert re.fullmatch(r"dev-[0-9a-f]{32}", payload["device_id"])
    assert apps[0].client_id == CLIENT
    assert apps[0].authority == f"https://login.microsoftonline.com/{TENANT}"
    assert apps[0].device_scopes == [f"{CLIENT}/.default"]


OIDC_FIXTURE = FIXTURE.with_name("client-discovery-oidc.json")


@pytest.mark.parametrize(
    "provider, scope, kind",
    [
        ("google", "openid email profile", "id_token"),
        ("okta", "openid profile offline_access", "access_token"),
        ("keycloak", "openid aidome-gateway", "access_token"),
    ],
)
def test_each_oidc_entry_signs_in_at_its_issuer_as_its_client(
    provider, scope, kind, monkeypatch, tmp_path
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv(oidc.CLIENT_SECRET_ENV, "fixture-secret")
    body = OIDC_FIXTURE.read_bytes()
    doc = json.loads(body)
    target = next(e for e in doc["gateway_auth"]["oidc"] if e["provider"] == provider)
    issuer = target["issuer"]
    posts = []
    exchange_requests = []

    def opener(request, timeout):
        url = request.full_url
        if url.endswith(cli.EXCHANGE_PATH):
            exchange_requests.append(request)
            return _Response(
                json.dumps({"access_token": "aid_pat_fixture", "expires_in": 3599}).encode()
            )
        if url.endswith("/.well-known/aidome-client.json"):
            return _Response(body)
        if url == issuer + "/.well-known/openid-configuration":
            meta = {
                "issuer": issuer,
                "device_authorization_endpoint": "https://idp.example.test/device",
                "token_endpoint": "https://idp.example.test/token",
            }
            return _Response(json.dumps(meta).encode())
        posts.append((url, parse_qs(request.data.decode())))
        if url.endswith("/device"):
            answer = {"device_code": "d", "user_code": "U", "verification_uri": "https://x.test"}
        else:
            answer = {kind: "eyJ.fixture", "expires_in": 3599}
        return _Response(json.dumps(answer).encode())

    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["--server", doc["api_base"], "--issuer", issuer],
        opener=opener,
        oidc_store=oidc.TokenStore(_Persistence()),
        sleep=lambda _seconds: None,
        stdout=out,
        stderr=err,
        find_browser=lambda: None,
    )

    assert code == 0, err.getvalue()
    assert out.getvalue() == "aid_pat_fixture"
    assert len(exchange_requests) == 1
    assert exchange_requests[0].get_header("Authorization") == "Bearer eyJ.fixture"
    payload = json.loads(exchange_requests[0].data)
    assert payload["client_name"] == "aidome-token"
    assert re.fullmatch(r"dev-[0-9a-f]{32}", payload["device_id"])
    assert posts[0][1] == {"client_id": [target["client_id"]], "scope": [scope]}
    assert posts[1][1]["client_id"] == [target["client_id"]]


class _Persistence:
    text = "{}"

    def load(self):
        return self.text

    def save(self, text):
        self.text = text
