"""Google Workspace, Okta and Keycloak sign-in through ``gateway_auth.oidc``."""

import base64
import io
import json
import socket
import urllib.error
from email.message import Message
from urllib.parse import parse_qs

import pytest

from aidome_token import cli, loopback, oidc

SERVER = "https://aidome.example.com"
CLIENT = "aidome-gateway-cli"
GOOGLE = "https://accounts.google.com"
OKTA = "https://corp.okta.example.com/oauth2/aus1a2b3c4d5e6f7g8h9"
KEYCLOAK = "https://sso.example.com/realms/corp"
NOW = 1_800_000_000


def jwt(exp):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).rstrip(b"=")
    return f"eyJhbGciOiJSUzI1NiJ9.{payload.decode()}.c2ln"


def entry(provider, issuer, **overrides):
    item = {"provider": provider, "issuer": issuer, "client_id": CLIENT}
    item.update(overrides)
    return item


def discovery(*entries, entra=()):
    auth = {"protected_resource_metadata": f"{SERVER}/.well-known/oauth-protected-resource"}
    if entra:
        auth["entra"] = list(entra)
    if entries:
        auth["oidc"] = list(entries)
    return {"api_base": SERVER, "cli_exchange": True, "gateway_auth": auth}


def metadata(issuer, **overrides):
    meta = {
        "issuer": issuer,
        "device_authorization_endpoint": f"{issuer}/device",
        "token_endpoint": f"{issuer}/token",
    }
    meta.update(overrides)
    return meta


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Idp:
    """The AIdome server and one identity provider, answering from queues."""

    def __init__(self, doc, issuer, meta=None):
        self.routes = {
            f"{SERVER}/.well-known/aidome-client.json": [doc],
            f"{issuer}/.well-known/openid-configuration": [meta or metadata(issuer)],
            f"{issuer}/device": [
                {
                    "device_code": "dev-123",
                    "user_code": "WDJB-MJHT",
                    "verification_uri": "https://idp.example.com/activate",
                    "expires_in": 600,
                    "interval": 5,
                }
            ],
            f"{issuer}/token": [],
        }
        self.calls = []  # (url, form)
        self.token_expirations = {}

    def token(self, *bodies):
        self.routes[next(u for u in self.routes if u.endswith("/token"))].extend(bodies)

    def __call__(self, request, timeout):
        url = request.full_url
        if url == SERVER + cli.EXCHANGE_PATH:
            self.calls.append((url, None))
            token = request.get_header("Authorization").removeprefix("Bearer ")
            expires_on = self.token_expirations.get(token, oidc.time.time() + 3600)
            return Response(
                json.dumps(
                    {
                        "access_token": token,
                        "expires_in": max(0, int(expires_on - oidc.time.time())),
                    }
                ).encode()
            )

        form = parse_qs(request.data.decode()) if request.data else None
        form = {k: v[0] for k, v in (form or {}).items()}
        self.calls.append((url, form))
        queue = self.routes[url]
        body = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(body, dict) and "error" in body and url.endswith("/token"):
            raise urllib.error.HTTPError(
                url, 400, "Bad Request", Message(), io.BytesIO(json.dumps(body).encode())
            )
        if url.endswith("/token") and isinstance(body, dict):
            token = body.get("id_token") or body.get("access_token")
            if token:
                self.token_expirations[token] = oidc._expires_at(body, token, oidc.time.time())
        return Response(json.dumps(body).encode())

    def posts(self, suffix):
        return [form for url, form in self.calls if url.endswith(suffix)]


class Persistence:
    def __init__(self, text="{}"):
        self.text = text

    def load(self):
        return self.text

    def save(self, text):
        self.text = text


class Clock:
    def __init__(self):
        self.now = NOW
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert len(self.sleeps) < 50, "kept polling past the device code's expiry"
        self.sleeps.append(seconds)
        self.now += seconds


def run(argv, idp, store=None, clock=None, browser=None):
    clock = clock or Clock()
    store = store or oidc.TokenStore(Persistence())
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["--server", SERVER, *argv],
        opener=idp,
        oidc_store=store,
        sleep=clock.sleep,
        stdout=out,
        stderr=err,
        find_browser=lambda: browser,
    )
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def clock(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    c = Clock()
    monkeypatch.setattr(oidc.time, "time", c)
    return c


def test_keycloak_signs_in_with_a_device_code_and_prints_the_access_token(clock):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK)
    idp.token(
        {"error": "authorization_pending"},
        {"access_token": jwt(NOW + 300), "refresh_token": "rt-1", "expires_in": 300},
    )

    code, out, err = run(["--format", "raw"], idp, clock=clock)

    assert code == 0, err
    assert out == jwt(NOW + 300)
    assert "https://idp.example.com/activate" in err and "WDJB-MJHT" in err
    assert idp.posts("/device") == [{"client_id": CLIENT, "scope": "openid"}]
    assert idp.posts("/token")[-1] == {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "device_code": "dev-123",
        "client_id": CLIENT,
    }
    assert clock.sleeps == [5, 5]


def test_okta_asks_for_a_refresh_token_and_slows_down_when_told(clock):
    idp = Idp(discovery(entry("okta", OKTA)), OKTA)
    idp.token({"error": "slow_down"}, {"access_token": "eyJ.okta", "expires_in": 3600})

    code, out, _err = run(["--format", "json"], idp, clock=clock)

    assert code == 0
    body = json.loads(out)
    assert body == {
        "access_token": "eyJ.okta",
        "token_type": "Bearer",
        "expires_on": NOW + 15 + 3600,
        "expires_in": 3600,
        "expires_at": "2027-01-15T09:00:15Z",
    }
    assert idp.posts("/device")[0]["scope"] == "openid profile offline_access"
    assert clock.sleeps == [5, 10]


def test_google_sends_its_id_token_and_the_client_secret_from_the_environment(clock, monkeypatch):
    monkeypatch.setenv(oidc.CLIENT_SECRET_ENV, "s3cret-from-env")
    idp = Idp(discovery(entry("google", GOOGLE)), GOOGLE)
    device = idp.routes[f"{GOOGLE}/device"][0]
    device["verification_url"] = device.pop("verification_uri")  # Google's name for it
    idp.token({"access_token": "ya29.opaque", "id_token": jwt(NOW + 3600), "expires_in": 3599})

    code, out, err = run(["--format", "raw"], idp, clock=clock)

    assert code == 0, err
    assert out == jwt(NOW + 3600)
    assert "https://idp.example.com/activate" in err
    assert idp.posts("/device") == [{"client_id": CLIENT, "scope": "openid email profile"}]
    assert idp.posts("/token")[0]["client_secret"] == "s3cret-from-env"  # pragma: allowlist secret
    assert "s3cret" not in out + err


def test_the_expiry_of_an_id_token_is_its_own_not_the_access_token_s(clock, monkeypatch):
    monkeypatch.setenv(oidc.CLIENT_SECRET_ENV, "s")
    idp = Idp(discovery(entry("google", GOOGLE)), GOOGLE)
    idp.token({"access_token": "ya29.opaque", "id_token": jwt(NOW + 1800), "expires_in": 3599})

    code, out, _err = run(["--format", "json"], idp, clock=clock)

    assert code == 0
    body = json.loads(out)
    assert body["expires_on"] == NOW + 1800
    assert body["expires_in"] == 1800 - 5  # one 5 s poll before the token came
    assert body["expires_at"] == "2027-01-15T08:30:00Z"


def test_an_expired_token_never_reports_negative_seconds_left(clock):
    out = io.StringIO()

    cli._print("t", 0, "json", out)

    assert json.loads(out.getvalue())["expires_in"] == 0


def test_google_without_a_client_secret_says_how_to_give_one(clock, monkeypatch):
    monkeypatch.delenv(oidc.CLIENT_SECRET_ENV, raising=False)
    idp = Idp(discovery(entry("google", GOOGLE)), GOOGLE)

    code, out, err = run([], idp, clock=clock)

    assert (code, out) == (1, "")
    assert oidc.CLIENT_SECRET_ENV in err
    assert idp.posts("/device") == []


def test_a_cached_token_is_reused_until_shortly_before_it_expires(clock):
    store = oidc.TokenStore(Persistence())
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK)
    idp.token({"access_token": "eyJ.first", "refresh_token": "rt-1", "expires_in": 300})
    assert run([], idp, store, clock)[:2] == (0, "eyJ.first")
    calls = len(idp.calls)

    clock.now += 200
    assert run([], idp, store, clock)[:2] == (0, "eyJ.first")
    assert [u for u, _ in idp.calls[calls:]] == [
        f"{SERVER}/.well-known/aidome-client.json",
        SERVER + cli.EXCHANGE_PATH,
    ]

    clock.now += 60  # inside the renewal margin
    idp.routes[f"{KEYCLOAK}/token"].clear()
    idp.token({"access_token": "eyJ.refreshed", "expires_in": 300})
    code, out, err = run([], idp, store, clock)

    assert (code, out, err) == (0, "eyJ.refreshed", "")
    assert idp.posts("/token")[-1] == {
        "grant_type": "refresh_token",
        "refresh_token": "rt-1",
        "client_id": CLIENT,
    }
    assert (
        oidc.TokenStore(store._persistence).get(f"{KEYCLOAK}|{CLIENT}")["refresh_token"] == "rt-1"
    )


def test_an_ended_session_falls_back_to_a_device_code(clock):
    store = oidc.TokenStore(Persistence())
    store.put(
        f"{KEYCLOAK}|{CLIENT}", {"token": "old", "expires_on": NOW - 1, "refresh_token": "rt"}
    )
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK)
    idp.token({"error": "invalid_grant"}, {"access_token": "eyJ.new", "expires_in": 300})

    code, out, err = run([], idp, store, clock)

    assert (code, out) == (0, "eyJ.new")
    assert "WDJB-MJHT" in err
    assert [f["grant_type"] for f in idp.posts("/token")] == [
        "refresh_token",
        "urn:ietf:params:oauth:grant-type:device_code",
    ]


def test_a_refresh_without_an_id_token_signs_in_again_for_google(clock, monkeypatch):
    monkeypatch.setenv(oidc.CLIENT_SECRET_ENV, "s")
    store = oidc.TokenStore(Persistence())
    store.put(f"{GOOGLE}|{CLIENT}", {"token": "old", "expires_on": NOW - 1, "refresh_token": "rt"})
    idp = Idp(discovery(entry("google", GOOGLE)), GOOGLE)
    idp.token(
        {"access_token": "ya29.only", "expires_in": 3599},
        {"id_token": "eyJ.id", "expires_in": 3599},
    )

    code, out, _err = run([], idp, store, clock)

    assert (code, out) == (0, "eyJ.id")


def test_logout_forgets_only_that_issuer_and_client(clock):
    store = oidc.TokenStore(Persistence())
    store.put(f"{KEYCLOAK}|{CLIENT}", {"token": "a", "expires_on": NOW + 999})
    store.put(f"{OKTA}|{CLIENT}", {"token": "b", "expires_on": NOW + 999})
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK)

    code, out, _err = run(["--logout"], idp, store, clock)

    assert (code, out) == (0, "")
    assert store.get(f"{KEYCLOAK}|{CLIENT}") == {}
    assert store.get(f"{OKTA}|{CLIENT}")["token"] == "b"
    assert len(idp.calls) == 1


@pytest.mark.parametrize(
    "provider, issuer, why",
    [
        ("google", "https://accounts.google.example.com", "is not https://accounts.google.com"),
        ("okta", "https://corp.okta.example.com", "org authorization server"),
        ("okta", "https://corp.okta.example.com/oauth2/", "org authorization server"),
        ("keycloak", "https://sso.example.com/auth", "not a Keycloak realm"),
        ("oidc", "http://sso.example.com", "not an https URL"),
        ("saml", "https://sso.example.com", "unknown provider"),
    ],
)
def test_an_issuer_that_cannot_be_that_provider_is_refused(clock, provider, issuer, why):
    idp = Idp(discovery(entry(provider, issuer)), issuer)

    code, out, err = run([], idp, clock=clock)

    assert (code, out) == (1, "")
    assert why in err
    assert len(idp.calls) == 1


def test_configuration_for_another_issuer_is_refused(clock):
    idp = Idp(
        discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, metadata("https://evil.example.com")
    )

    code, _out, err = run([], idp, clock=clock)

    assert code == 1
    assert "another issuer" in err
    assert idp.posts("/device") == []


def test_an_issuer_without_the_device_grant_says_what_to_enable(clock):
    meta = metadata(KEYCLOAK)
    del meta["device_authorization_endpoint"]
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, meta)

    code, _out, err = run([], idp, clock=clock)

    assert code == 1
    assert "device authorization grant" in err


def test_an_endpoint_that_is_not_https_is_refused(clock):
    meta = metadata(KEYCLOAK, token_endpoint="http://sso.example.com/realms/corp/token")
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, meta)

    code, _out, err = run([], idp, clock=clock)

    assert code == 1
    assert "publishes no https token_endpoint" in err
    assert idp.posts("/device") == []


def test_a_denied_sign_in_prints_no_token(clock):
    idp = Idp(discovery(entry("okta", OKTA)), OKTA)
    idp.token({"error": "access_denied", "error_description": "The user denied the request."})

    code, out, err = run([], idp, clock=clock)

    assert (code, out) == (1, "")
    assert "Sign-in failed" in err and "denied" in err


def test_an_expired_device_code_stops_polling(clock):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK)
    idp.routes[f"{KEYCLOAK}/device"][0]["expires_in"] = 12
    idp.token({"error": "authorization_pending"})

    code, out, err = run([], idp, clock=clock)

    assert (code, out) == (1, "")
    assert "expired" in err
    assert clock.sleeps == [5, 5, 5]


def test_entra_and_oidc_targets_are_chosen_between_by_issuer(clock):
    entra = {
        "issuer": "https://login.microsoftonline.com/3c8e5a1d-4b2f-4e6a-9d7c-1f0b2a3e4d5c/v2.0",
        "tenant_id": "3c8e5a1d-4b2f-4e6a-9d7c-1f0b2a3e4d5c",
        "client_id": "6e1f4c2a-0b5d-4e8f-9a3c-7d2b1e0f9c8a",
        "scopes": ["6e1f4c2a-0b5d-4e8f-9a3c-7d2b1e0f9c8a/.default"],
    }
    doc = discovery(entry("keycloak", KEYCLOAK), entra=[entra])
    idp = Idp(doc, KEYCLOAK)
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})

    code, _out, err = run([], idp, clock=clock)
    assert code == 1
    assert "--issuer" in err and "(keycloak," in err and "(entra," in err

    code, out, _err = run(["--issuer", KEYCLOAK + "/"], idp, clock=clock)
    assert (code, out) == (0, "eyJ.kc")


def test_a_target_without_a_client_takes_it_from_the_command_line(clock):
    item = entry("keycloak", KEYCLOAK)
    del item["client_id"]
    idp = Idp(discovery(item), KEYCLOAK)
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})

    code, _out, err = run([], idp, clock=clock)
    assert code == 1 and "--client-id" in err

    code, out, _err = run(["--client-id", "my-cli"], idp, clock=clock)
    assert (code, out) == (0, "eyJ.kc")
    assert idp.posts("/device")[-1]["client_id"] == "my-cli"


def test_scopes_from_the_server_replace_the_defaults(clock):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK, scopes=["openid", "aidome-gateway"])), KEYCLOAK)
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})

    assert run([], idp, clock=clock)[0] == 0
    assert idp.posts("/device")[0]["scope"] == "openid aidome-gateway"


def test_an_unreadable_cache_is_treated_as_empty():
    assert oidc.TokenStore(Persistence("not json")).get("x") == {}
    assert oidc.TokenStore(Persistence("[1]")).get("x") == {}


def browser_meta(issuer):
    return metadata(issuer, authorization_endpoint=f"{issuer}/authorize")


def test_with_a_browser_keycloak_signs_in_there_with_pkce(clock, any_port, fake_browser):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, browser_meta(KEYCLOAK))
    idp.token({"access_token": "eyJ.kc", "refresh_token": "rt", "expires_in": 300})
    browser = fake_browser({"code": "the-code"})

    code, out, err = run([], idp, clock=clock, browser=browser)

    assert code == 0, err
    assert out == "eyJ.kc"
    assert browser.urls[0].startswith(f"{KEYCLOAK}/authorize?")
    sent = browser.params
    exchange = idp.posts("/token")
    assert exchange == [
        {
            "grant_type": "authorization_code",
            "code": "the-code",
            "redirect_uri": sent["redirect_uri"],
            "client_id": CLIENT,
            "code_verifier": exchange[0]["code_verifier"],
        }
    ]
    assert loopback.s256(exchange[0]["code_verifier"]) == sent["code_challenge"]
    assert idp.posts("/device") == []
    assert clock.sleeps == []


def test_the_browser_sign_in_is_cached_and_refreshed_like_a_device_one(
    clock, any_port, fake_browser
):
    store = oidc.TokenStore(Persistence())
    idp = Idp(discovery(entry("okta", OKTA)), OKTA, browser_meta(OKTA))
    idp.token(
        {"access_token": "eyJ.first", "refresh_token": "rt", "expires_in": 300},
        {"access_token": "eyJ.second", "expires_in": 300},
    )
    run([], idp, store=store, clock=clock, browser=fake_browser())

    clock.now += 600
    browser = fake_browser()
    code, out, _err = run([], idp, store=store, clock=clock, browser=browser)

    assert code == 0
    assert out == "eyJ.second"
    assert browser.urls == []
    assert idp.posts("/token")[-1]["grant_type"] == "refresh_token"


def test_okta_asks_for_its_default_scopes_in_the_browser(clock, any_port, fake_browser):
    idp = Idp(discovery(entry("okta", OKTA)), OKTA, browser_meta(OKTA))
    idp.token({"access_token": "eyJ.okta", "expires_in": 300})
    browser = fake_browser()

    run([], idp, clock=clock, browser=browser)

    assert browser.params["scope"] == "openid profile offline_access"


def test_google_signs_in_with_a_device_code_even_with_a_browser(clock, monkeypatch, fake_browser):
    monkeypatch.setenv(oidc.CLIENT_SECRET_ENV, "s")
    idp = Idp(discovery(entry("google", GOOGLE)), GOOGLE, browser_meta(GOOGLE))
    idp.token({"id_token": jwt(NOW + 1800), "expires_in": 3599})
    browser = fake_browser()

    code, _out, err = run([], idp, clock=clock, browser=browser)

    assert code == 0, err
    assert browser.urls == []
    assert len(idp.posts("/device")) == 1


def test_device_code_flag_skips_the_browser(clock, fake_browser):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, browser_meta(KEYCLOAK))
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})
    browser = fake_browser()

    code, _out, err = run(["--device-code"], idp, clock=clock, browser=browser)

    assert code == 0
    assert browser.urls == []
    assert "WDJB-MJHT" in err


def test_an_issuer_without_an_authorization_endpoint_uses_a_device_code(clock, fake_browser):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK)
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})
    browser = fake_browser()

    code, _out, _err = run([], idp, clock=clock, browser=browser)

    assert code == 0
    assert browser.urls == []
    assert len(idp.posts("/device")) == 1


def test_a_taken_redirect_port_falls_back_to_a_device_code(clock, monkeypatch, fake_browser):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, browser_meta(KEYCLOAK))
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})
    browser = fake_browser()
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        monkeypatch.setattr(loopback, "REDIRECT_PORT", taken.getsockname()[1])

        code, out, err = run([], idp, clock=clock, browser=browser)

    assert code == 0, err
    assert out == "eyJ.kc"
    assert "Signing in with a device code instead" in err
    assert browser.urls == []
    assert len(idp.posts("/device")) == 1


def test_a_refused_code_exchange_prints_no_token(clock, any_port, fake_browser):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, browser_meta(KEYCLOAK))
    idp.token({"error": "invalid_grant", "error_description": "Code not valid"})

    code, out, err = run([], idp, clock=clock, browser=fake_browser())

    assert code == 1
    assert out == ""
    assert "Code not valid" in err


def test_a_sign_in_denied_in_the_browser_prints_no_token(clock, any_port, fake_browser):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, browser_meta(KEYCLOAK))
    browser = fake_browser({"error": "access_denied"})

    code, out, err = run([], idp, clock=clock, browser=browser)

    assert code == 1
    assert out == ""
    assert "access_denied" in err
    assert idp.posts("/token") == []


def test_a_client_secret_goes_with_the_code_exchange_too(
    clock, any_port, monkeypatch, fake_browser
):
    monkeypatch.setenv(oidc.CLIENT_SECRET_ENV, "kc-secret")
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, browser_meta(KEYCLOAK))
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})

    run([], idp, clock=clock, browser=fake_browser())

    assert idp.posts("/token")[0]["client_secret"] == "kc-secret"  # pragma: allowlist secret


def test_an_authorization_endpoint_that_is_not_https_is_not_used(clock, fake_browser):
    meta = metadata(KEYCLOAK, authorization_endpoint="http://sso.example.com/realms/corp/auth")
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), KEYCLOAK, meta)
    idp.token({"access_token": "eyJ.kc", "expires_in": 300})
    browser = fake_browser()

    code, _out, _err = run([], idp, clock=clock, browser=browser)

    assert code == 0
    assert browser.urls == []
    assert len(idp.posts("/device")) == 1


# An issuer the server does not list, named with --issuer and --client-id.


def test_a_keycloak_realm_the_server_does_not_list_signs_in_with_the_client_given(clock):
    idp = Idp(discovery(), KEYCLOAK)
    idp.token({"access_token": jwt(NOW + 300), "expires_in": 300})

    code, out, err = run(["--issuer", KEYCLOAK, "--client-id", CLIENT], idp, clock=clock)

    assert code == 0, err
    assert out == jwt(NOW + 300)
    assert idp.posts("/device") == [{"client_id": CLIENT, "scope": "openid"}]


def test_okta_named_on_the_command_line_takes_the_scopes_given(clock):
    idp = Idp(discovery(entry("keycloak", KEYCLOAK)), OKTA)
    idp.token({"access_token": "eyJ.okta", "expires_in": 3600})

    code, out, err = run(
        ["--issuer", OKTA, "--client-id", CLIENT, "--scopes", "openid,profile"], idp, clock=clock
    )

    assert (code, out) == (0, "eyJ.okta"), err
    assert idp.posts("/device") == [{"client_id": CLIENT, "scope": "openid profile"}]


def test_okta_named_on_the_command_line_defaults_to_a_refresh_token(clock):
    idp = Idp(discovery(), OKTA)
    idp.token({"access_token": "eyJ.okta", "expires_in": 3600})

    code, _out, err = run(["--issuer", OKTA, "--client-id", CLIENT], idp, clock=clock)

    assert code == 0, err
    assert idp.posts("/device")[0]["scope"] == "openid profile offline_access"


def test_google_named_on_the_command_line_still_needs_its_client_secret(clock, monkeypatch):
    monkeypatch.delenv(oidc.CLIENT_SECRET_ENV, raising=False)
    idp = Idp(discovery(), GOOGLE)

    code, out, err = run(["--issuer", GOOGLE, "--client-id", CLIENT], idp, clock=clock)

    assert (code, out) == (1, "")
    assert oidc.CLIENT_SECRET_ENV in err


@pytest.mark.parametrize(
    ("issuer", "reason"),
    [
        ("https://corp.okta.com", "org authorization server"),
        ("http://sso.example.com/realms/corp", "not an https URL"),
    ],
)
def test_a_named_issuer_goes_through_the_provider_checks(clock, issuer, reason):
    idp = Idp(discovery(), issuer)

    code, out, err = run(["--issuer", issuer, "--client-id", CLIENT], idp, clock=clock)

    assert (code, out) == (1, "")
    assert reason in err
    assert [url for url, _ in idp.calls] == [f"{SERVER}/.well-known/aidome-client.json"]


def test_a_named_issuer_whose_discovery_names_another_issuer_is_refused(clock):
    idp = Idp(discovery(), KEYCLOAK, meta=metadata("https://evil.example.com/realms/corp"))

    code, out, err = run(["--issuer", KEYCLOAK, "--client-id", CLIENT], idp, clock=clock)

    assert (code, out) == (1, "")
    assert "another issuer" in err
