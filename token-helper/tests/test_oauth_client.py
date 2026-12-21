"""The shared public client a server links as ``gateway_auth.oauth_client``."""

import io
import json
import socket
import urllib.error
from pathlib import Path

import pytest
from test_oidc import KEYCLOAK, OKTA, SERVER, Clock, Idp, browser_meta, discovery, entry, run

from aidome_token import cli, oidc

LINK = f"{SERVER}/api/client/v1/gateway-oauth.json"
FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(oidc.time, "time", c)
    return c


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def profile(port=51121, **overrides):
    body = {
        "resource": SERVER,
        "resource_metadata": f"{SERVER}/.well-known/oauth-protected-resource",
        "issuer": KEYCLOAK,
        "client_id": "aidome-coding-tools",
        "redirect_uri": f"http://127.0.0.1:{port}/callback",
        "scopes": ["openid"],
        "response_type": "code",
        "code_challenge_method": "S256",
        "token_endpoint_auth_method": "none",
    }
    body.update(overrides)
    return body


def linked(*entries, link=LINK):
    doc = discovery(*entries)
    doc["gateway_auth"]["oauth_client"] = link
    return doc


def server(doc, body, issuer=KEYCLOAK):
    idp = Idp(doc, issuer, browser_meta(issuer))
    idp.routes[LINK] = [body]
    return idp


class Missing:
    """An opener whose ``url`` answers ``code``; everything else goes to ``idp``."""

    def __init__(self, idp, url, code):
        self.idp, self.url, self.code = idp, url, code

    def __call__(self, request, timeout):
        if request.full_url == self.url:
            raise urllib.error.HTTPError(self.url, self.code, "x", {}, io.BytesIO(b"{}"))
        return self.idp(request, timeout)


def test_the_linked_client_signs_in_in_the_browser_on_its_callback_port(clock, fake_browser):
    port = free_port()
    idp = server(linked(), profile(port))
    idp.token({"access_token": "eyJ.shared", "refresh_token": "rt", "expires_in": 300})
    browser = fake_browser({"code": "the-code"})

    code, out, err = run([], idp, clock=clock, browser=browser)

    assert code == 0, err
    assert out == "eyJ.shared"
    assert browser.params["client_id"] == "aidome-coding-tools"
    assert browser.params["redirect_uri"] == f"http://127.0.0.1:{port}/callback"
    assert browser.params["scope"] == "openid"
    assert browser.params["code_challenge_method"] == "S256"
    assert idp.posts("/token")[0]["redirect_uri"] == f"http://127.0.0.1:{port}/callback"


def test_a_client_named_on_another_origin_is_not_fetched(clock):
    idp = server(linked(link="https://elsewhere.example.com/gateway-oauth.json"), profile())

    code, out, err = run([], idp, clock=clock)

    assert code == 1
    assert out == ""
    assert "not on https://aidome.example.com" in err
    assert all("elsewhere" not in url for url, _ in idp.calls)


def test_no_approved_client_says_nothing_extra(clock):
    idp = server(linked(), profile())

    code, _, err = run([], Missing(idp, LINK, 404), clock=clock)

    assert code == 1
    assert "does not offer single sign-on" in err
    assert LINK not in err


def test_a_failing_client_profile_is_reported_and_the_listed_issuers_still_work(clock):
    idp = server(linked(entry("okta", OKTA)), profile(), issuer=OKTA)
    idp.token({"access_token": "eyJ.okta", "expires_in": 300})
    idp.routes[f"{OKTA}/device"] = [
        {"device_code": "d", "user_code": "U", "verification_uri": "https://x", "interval": 1}
    ]

    code, out, err = run([], Missing(idp, LINK, 503), clock=clock)

    assert code == 0, err
    assert out == "eyJ.okta"
    assert "answered HTTP 503" in err


@pytest.mark.parametrize(
    "overrides",
    [
        {"code_challenge_method": "plain"},
        {"token_endpoint_auth_method": "client_secret_basic"},
        {"response_type": "token"},
        {"redirect_uri": "https://evil.example.com/callback"},
        {"redirect_uri": "http://localhost:51121/callback"},
        {"redirect_uri": "http://127.0.0.1:1023/callback"},
        {"issuer": "http://sso.example.com/realms/corp"},
        {"client_id": ""},
        {"scopes": "openid"},
    ],
)
def test_a_client_that_is_not_a_pkce_public_client_on_loopback_is_ignored(clock, overrides):
    idp = server(linked(), profile(**overrides))

    code, out, err = run([], idp, clock=clock)

    assert code == 1
    assert out == ""
    assert f"ignoring the sign-in client at {LINK}" in err


def test_an_entra_client_is_left_to_the_entra_list(clock):
    entra = "https://login.microsoftonline.com/3c8e5a1d-4b2f-4e6a-9d7c-1f0b2a3e4d5c/v2.0"
    idp = server(linked(), profile(issuer=entra))

    code, _, err = run([], idp, clock=clock)

    assert code == 1
    assert "ignoring" not in err
    assert "does not offer single sign-on" in err


def test_a_client_the_server_already_lists_is_offered_once(clock, any_port, fake_browser):
    listed = entry("keycloak", KEYCLOAK, client_id="aidome-coding-tools")
    idp = server(linked(listed), profile())
    idp.token({"access_token": "eyJ.once", "expires_in": 300})

    code, out, err = run([], idp, clock=clock, browser=fake_browser({"code": "c"}))

    assert code == 0, err
    assert out == "eyJ.once"


def test_issuer_chooses_the_linked_client_among_others(clock, fake_browser):
    port = free_port()
    idp = server(linked(entry("okta", OKTA)), profile(port))
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})
    browser = fake_browser({"code": "c"})

    code, out, err = run(["--issuer", KEYCLOAK], idp, clock=clock, browser=browser)

    assert code == 0, err
    assert out == "eyJ.kc"
    assert browser.params["redirect_uri"] == f"http://127.0.0.1:{port}/callback"


def test_the_contract_fixtures_give_a_keycloak_target_on_the_profile_port():
    doc = json.loads((FIXTURES / "client-discovery-oauth-client.json").read_text())
    body = json.loads((FIXTURES / "gateway-oauth.json").read_text())
    base = doc["api_base"]

    def opener(request, timeout):
        assert request.full_url == doc["gateway_auth"]["oauth_client"]
        return io.BytesIO(json.dumps(body).encode())

    class Ctx(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    result = cli.with_oauth_client(
        base, doc, lambda r, timeout: Ctx(opener(r, timeout).read()), io.StringIO()
    )

    assert result["gateway_auth"]["oidc"] == [
        {
            "provider": "keycloak",
            "issuer": "https://sso.example.test/realms/corp",
            "client_id": "aidome-coding-tools",
            "scopes": ["openid"],
            "redirect_port": 51121,
        }
    ]
