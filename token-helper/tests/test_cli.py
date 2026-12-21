import io
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from email.message import Message

import pytest

from aidome_token import cli

SERVER = "https://aidome.example.com"
TENANT = "3c8e5a1d-4b2f-4e6a-9d7c-1f0b2a3e4d5c"
CLIENT = "6e1f4c2a-0b5d-4e8f-9a3c-7d2b1e0f9c8a"
OTHER_TENANT = "11111111-2222-4333-8444-555555555555"


def target(**overrides):
    entry = {
        "issuer": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "tenant_id": TENANT,
        "client_id": CLIENT,
        "scopes": [f"{CLIENT}/.default"],
    }
    entry.update(overrides)
    return entry


def discovery(*targets):
    doc = {"api_base": SERVER, "cli_exchange": True}
    if targets:
        doc["gateway_auth"] = {
            "protected_resource_metadata": f"{SERVER}/.well-known/oauth-protected-resource",
            "entra": list(targets),
        }
    return doc


class FakeResponse(io.BytesIO):
    def __init__(self, body):
        super().__init__(body)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    def __init__(self, doc, exchange_response=None, exchange_error=None, discovery_error=None):
        self.doc = doc
        self.exchange_response = exchange_response or {
            "access_token": "aid_pat_fixture",
            "expires_in": 3599,
        }
        self.exchange_error = exchange_error
        self.discovery_error = discovery_error
        self.urls = []
        self.requests = []

    def __call__(self, request, timeout):
        self.urls.append(request.full_url)
        self.requests.append(request)
        if request.full_url.endswith(cli.EXCHANGE_PATH):
            if self.exchange_error:
                raise self.exchange_error
            body = self.exchange_response
        else:
            if self.discovery_error:
                raise self.discovery_error
            body = self.doc
        return FakeResponse(json.dumps(body).encode())


class FakeCache:
    def __init__(self):
        self.id_tokens = []  # (home_account_id, realm)

    def search(self, credential_type, target=None, query=None):
        assert credential_type == "Account"
        realm = (query or {}).get("realm")
        return [{"home_account_id": h, "realm": r} for h, r in self.id_tokens if r == realm]


class FakeApp:
    """Stands in for msal.PublicClientApplication."""

    instances = []

    def __init__(self, client_id, authority=None, token_cache=None):
        self.client_id = client_id
        self.authority = authority
        self.accounts = []
        self.silent_result = None
        self.device_result = {"access_token": "eyJ.device", "expires_in": 3599}
        self.device_flows = 0
        self.interactive_calls = []
        self.interactive_result = {"access_token": "eyJ.browser", "expires_in": 3599}
        self.silent_calls = []
        self.removed = []
        self.token_cache = FakeCache()
        FakeApp.instances.append(self)

    def get_accounts(self, username=None):
        return [a for a in self.accounts if username in (None, a["username"])]

    def acquire_token_silent(self, scopes, account):
        self.silent_calls.append((scopes, account))
        return self.silent_result

    def initiate_device_flow(self, scopes):
        self.device_flows += 1
        return {"user_code": "ABCD", "message": "To sign in, use a web browser and enter ABCD."}

    def acquire_token_by_device_flow(self, flow):
        return self.device_result

    def acquire_token_interactive(self, scopes, **kwargs):
        self.interactive_calls.append((scopes, kwargs))
        kwargs["on_before_launching_ui"](ui="browser")
        return self.interactive_result

    def remove_account(self, account):
        self.removed.append(account)


@pytest.fixture(autouse=True)
def _reset():
    FakeApp.instances = []


def run(
    argv,
    doc,
    app_setup=None,
    browser=None,
    exchange_response=None,
    exchange_error=None,
    discovery_error=None,
    cache_home=None,
):
    opener = Opener(doc, exchange_response, exchange_error, discovery_error)

    def factory(client_id, authority):
        app = FakeApp(client_id, authority=authority)
        if app_setup:
            app_setup(app)
        return app

    out, err = io.StringIO(), io.StringIO()
    original_cache_home = os.environ.get("XDG_CACHE_HOME")
    temporary = tempfile.TemporaryDirectory() if cache_home is None else None
    cache_root = cache_home if cache_home is not None else temporary.name
    os.environ["XDG_CACHE_HOME"] = cache_root
    try:
        code = cli.main(
            argv,
            opener=opener,
            app_factory=factory,
            stdout=out,
            stderr=err,
            find_browser=lambda: browser,
        )
    finally:
        if original_cache_home is None:
            os.environ.pop("XDG_CACHE_HOME", None)
        else:
            os.environ["XDG_CACHE_HOME"] = original_cache_home
        if temporary is not None:
            temporary.cleanup()
    return code, out.getvalue(), err.getvalue(), opener


def test_raw_prints_only_the_token_on_stdout_and_the_prompt_on_stderr():
    code, out, err, opener = run(["--server", SERVER + "/", "--format", "raw"], discovery(target()))

    assert code == 0
    assert out == "aid_pat_fixture"
    assert "enter ABCD" in err
    assert opener.urls == [
        f"{SERVER}/.well-known/aidome-client.json",
        f"{SERVER}{cli.EXCHANGE_PATH}",
    ]
    exchange_request = opener.requests[1]
    assert exchange_request.get_header("Authorization") == "Bearer eyJ.device"
    payload = json.loads(exchange_request.data)
    assert payload["client_name"] == "aidome-token"
    assert re.fullmatch(r"dev-[0-9a-f]{32}", payload["device_id"])
    app = FakeApp.instances[0]
    assert app.client_id == CLIENT
    assert app.authority == f"https://login.microsoftonline.com/{TENANT}"


@pytest.fixture
def tokyo(monkeypatch):
    """Run in a non-UTC local zone, so a timestamp printed in local time shows."""
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_json_reports_the_token_and_when_it_expires(monkeypatch, tokyo):
    monkeypatch.setattr(cli.time, "time", lambda: 1_800_000_000.4)
    code, out, _err, _ = run(["--server", SERVER, "--format", "json"], discovery(target()))

    assert code == 0
    assert json.loads(out) == {
        "access_token": "aid_pat_fixture",
        "token_type": "Bearer",
        "expires_on": 1_800_003_599,
        "expires_in": 3599,
        "expires_at": "2027-01-15T08:59:59Z",
    }


@pytest.mark.parametrize(
    "status, message",
    [
        (401, "AIdome rejected identity token (HTTP 401)"),
        (403, "AIdome rejected identity token (HTTP 403)"),
        (500, "AIdome token exchange failed (HTTP 500)"),
    ],
)
def test_http_exchange_errors_fail_closed(status, message):
    error = urllib.error.HTTPError(
        SERVER + cli.EXCHANGE_PATH, status, "exchange failed", Message(), io.BytesIO()
    )

    code, out, err, _ = run(["--server", SERVER], discovery(target()), exchange_error=error)

    assert code == 1
    assert out == ""
    assert message in err


def test_discovery_without_exchange_marker_preserves_the_idp_token():
    doc = discovery(target())
    doc.pop("cli_exchange")

    code, out, _err, opener = run(["--server", SERVER], doc)

    assert (code, out) == (0, "eyJ.device")
    assert opener.urls == [f"{SERVER}/.well-known/aidome-client.json"]


def test_exchange_marker_inside_gateway_auth_enables_exchange():
    doc = discovery(target())
    doc.pop("cli_exchange")
    doc["gateway_auth"]["cli_exchange"] = True

    code, out, _err, opener = run(["--server", SERVER], doc)

    assert (code, out) == (0, "aid_pat_fixture")
    assert opener.urls[-1] == SERVER + cli.EXCHANGE_PATH


def test_404_discovery_uses_explicit_legacy_entra_inputs_and_prints_raw_token():
    error = urllib.error.HTTPError(
        SERVER + cli.DISCOVERY_PATH, 404, "not found", Message(), io.BytesIO()
    )

    code, out, _err, opener = run(
        ["--server", SERVER, "--issuer", target()["issuer"], "--client-id", CLIENT],
        {},
        discovery_error=error,
    )

    assert (code, out) == (0, "eyJ.device")
    assert opener.urls == [SERVER + cli.DISCOVERY_PATH]


@pytest.mark.parametrize(
    "location",
    ["https://attacker.example/collect", "http://aidome.example.com/collect"],
)
def test_exchange_redirects_fail_closed_without_printing_a_token(location):
    headers = Message()
    headers["Location"] = location
    error = urllib.error.HTTPError(
        SERVER + cli.EXCHANGE_PATH, 302, "redirect", headers, io.BytesIO()
    )

    code, out, err, _ = run(["--server", SERVER], discovery(target()), exchange_error=error)

    assert code == 1
    assert out == ""
    assert "redirected to another origin" in err


def test_urllib_redirect_handler_never_builds_a_redirect_request():
    handler = cli._NoRedirectHandler()
    request = cli.urllib.request.Request(SERVER + cli.EXCHANGE_PATH)

    assert (
        handler.redirect_request(
            request,
            io.BytesIO(),
            302,
            "Found",
            Message(),
            "https://attacker.example/collect",
        )
        is None
    )


def test_a_valid_gateway_pat_is_reused_and_refresh_rotates_it(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    response = {"access_token": "aid_pat_long_lived", "expires_in": 7201}
    code, out, _err, first = run(
        ["--server", SERVER],
        discovery(target()),
        exchange_response=response,
        cache_home=str(tmp_path),
    )
    first_payload = json.loads(first.requests[1].data)

    code_again, out_again, _err, second = run(
        ["--server", SERVER],
        discovery(target()),
        exchange_response=response,
        cache_home=str(tmp_path),
    )
    assert (code, out) == (0, "aid_pat_long_lived")
    assert (code_again, out_again) == (0, "aid_pat_long_lived")
    assert second.urls == [SERVER + cli.DISCOVERY_PATH]

    code_refresh, _out_refresh, _err, refreshed = run(
        ["--server", SERVER, "--refresh"],
        discovery(target()),
        exchange_response=response,
        cache_home=str(tmp_path),
    )
    refresh_payload = json.loads(refreshed.requests[1].data)
    assert code_refresh == 0
    assert first_payload["device_id"] == refresh_payload["device_id"]


def test_force_refresh_environment_override_and_client_name_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    response = {"access_token": "aid_pat_long_lived", "expires_in": 7201}
    args = ["--server", SERVER, "--client-name", "codex"]
    run(args, discovery(target()), exchange_response=response, cache_home=str(tmp_path))
    code, _out, _err, cached = run(
        args, discovery(target()), exchange_response=response, cache_home=str(tmp_path)
    )
    assert code == 0
    assert cached.urls == [SERVER + cli.DISCOVERY_PATH]

    code, _out, _err, other_client = run(
        ["--server", SERVER, "--client-name", "goose"],
        discovery(target()),
        exchange_response=response,
        cache_home=str(tmp_path),
    )
    assert code == 0
    assert json.loads(other_client.requests[1].data)["client_name"] == "goose"
    assert len(other_client.urls) == 2

    monkeypatch.setenv("AIDOME_FORCE_REFRESH", "1")
    code, _out, _err, refreshed = run(
        args, discovery(target()), exchange_response=response, cache_home=str(tmp_path)
    )
    assert code == 0
    assert len(refreshed.urls) == 2
    assert json.loads(refreshed.requests[1].data)["client_name"] == "codex"


def test_parallel_misses_exchange_only_once(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    barrier = threading.Barrier(2)
    openers = [
        Opener(discovery(target()), {"access_token": "aid_pat_shared", "expires_in": 7201})
        for _ in range(2)
    ]

    def invoke(opener):
        out, err = io.StringIO(), io.StringIO()

        def factory(client_id, authority):
            app = FakeApp(client_id, authority=authority)
            barrier.wait(timeout=3)
            return app

        code = cli.main(
            ["--server", SERVER],
            opener=opener,
            app_factory=factory,
            stdout=out,
            stderr=err,
            find_browser=lambda: None,
        )
        return code, out.getvalue(), err.getvalue()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(invoke, openers))

    assert all(code == 0 and token == "aid_pat_shared" for code, token, _err in results)
    assert sum(url.endswith(cli.EXCHANGE_PATH) for opener in openers for url in opener.urls) == 1


@pytest.mark.parametrize(
    "error",
    [urllib.error.URLError("offline"), OSError("offline")],
)
def test_an_unreachable_exchange_falls_back_to_the_short_lived_idp_token(error):
    code, out, err, opener = run(["--server", SERVER], discovery(target()), exchange_error=error)

    assert code == 0
    assert out == "eyJ.device"
    assert "exchange unreachable; using short-lived IdP token" in err
    assert opener.urls[-1] == SERVER + cli.EXCHANGE_PATH


def test_a_cached_account_of_the_tenant_signs_in_silently():
    def setup(app):
        app.accounts = [
            {"username": "a@other.example", "home_account_id": f"x.{OTHER_TENANT}"},
            {"username": "dev@corp.example", "home_account_id": f"y.{TENANT}"},
        ]
        app.token_cache.id_tokens = [(f"x.{OTHER_TENANT}", OTHER_TENANT), (f"y.{TENANT}", TENANT)]
        app.silent_result = {"access_token": "eyJ.silent", "expires_in": 3000}

    code, out, err, _ = run(["--server", SERVER, "--format", "raw"], discovery(target()), setup)

    assert (code, out, err) == (0, "aid_pat_fixture", "")
    app = FakeApp.instances[0]
    assert app.device_flows == 0
    assert app.silent_calls == [([f"{CLIENT}/.default"], app.accounts[1])]


def test_an_expired_session_falls_back_to_a_device_code_sign_in():
    def setup(app):
        app.accounts = [{"username": "dev@corp.example", "home_account_id": f"y.{TENANT}"}]
        app.token_cache.id_tokens = [(f"y.{TENANT}", TENANT)]

    code, out, _err, _ = run(["--server", SERVER, "--format", "raw"], discovery(target()), setup)

    assert (code, out) == (0, "aid_pat_fixture")
    assert FakeApp.instances[0].device_flows == 1


def test_a_server_without_single_sign_on_says_so():
    code, out, err, _ = run(["--server", SERVER], discovery())

    assert code == 1
    assert out == ""
    assert "does not offer single sign-on" in err


def test_a_target_without_a_client_needs_one_on_the_command_line():
    doc = discovery(target(client_id=None))
    del doc["gateway_auth"]["entra"][0]["client_id"]

    code, _out, err, _ = run(["--server", SERVER], doc)
    assert code == 1
    assert "--client-id" in err

    code, out, _err, _ = run(["--server", SERVER, "--client-id", CLIENT, "--format", "raw"], doc)
    assert (code, out) == (0, "aid_pat_fixture")


def test_several_tenants_need_an_issuer_choice():
    other = target(
        issuer=f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0", tenant_id=OTHER_TENANT
    )
    doc = discovery(target(), other)

    code, _out, err, _ = run(["--server", SERVER], doc)
    assert code == 1
    assert "--issuer" in err and OTHER_TENANT in err

    code, _out, _err, _ = run(["--server", SERVER, "--issuer", other["issuer"]], doc)
    assert code == 0
    assert FakeApp.instances[-1].authority == f"https://login.microsoftonline.com/{OTHER_TENANT}"


@pytest.mark.parametrize(
    "bad",
    [
        {"issuer": f"https://evil.example/{TENANT}/v2.0"},
        {"issuer": "https://login.microsoftonline.com/common/v2.0", "tenant_id": "common"},
        {"tenant_id": OTHER_TENANT},
    ],
)
def test_an_authority_that_is_not_a_pinned_entra_tenant_is_refused(bad):
    code, out, err, _ = run(["--server", SERVER], discovery(target(**bad)))

    assert code == 1
    assert out == ""
    assert "not a Microsoft Entra ID tenant" in err
    assert FakeApp.instances == []


def test_plain_http_is_refused_except_on_this_machine():
    code, _out, err, opener = run(["--server", "http://aidome.example.com"], discovery(target()))
    assert code == 1
    assert "https" in err
    assert opener.urls == []

    code, _out, _err, _ = run(["--server", "http://localhost:8443"], discovery(target()))
    assert code == 0


def test_a_failed_sign_in_prints_no_token():
    def setup(app):
        app.device_result = {"error": "authorization_pending", "error_description": "AADSTS70016"}

    code, out, err, _ = run(["--server", SERVER, "--format", "raw"], discovery(target()), setup)

    assert code == 1
    assert out == ""
    assert "Sign-in failed" in err and "AADSTS70016" in err


CONFIDENTIAL = (
    "AADSTS7000218: The request body must contain the following parameter: "
    "'client_assertion' or 'client_secret'."
)


@pytest.mark.parametrize(
    "failure",
    [
        {"error": "invalid_client", "error_description": CONFIDENTIAL},
        {"error": "invalid_client", "error_description": "elsewhere", "error_codes": [7000218]},
    ],
)
def test_device_code_on_a_confidential_app_says_to_allow_public_client_flows(failure):
    def setup(app):
        app.device_result = failure

    code, out, err, _ = run(["--server", SERVER, "--format", "raw"], discovery(target()), setup)

    assert code == 1
    assert out == ""
    assert "Allow public client flows to Yes" in err
    assert "Mobile and desktop" not in err


def test_a_browser_sign_in_on_a_web_redirect_says_to_move_it_to_desktop():
    def setup(app):
        app.interactive_result = {"error": "invalid_client", "error_description": CONFIDENTIAL}

    code, out, err, _ = run(
        ["--server", SERVER], discovery(target()), setup, browser=lambda url: True
    )

    assert code == 1
    assert out == ""
    assert "AADSTS7000218" in err
    assert "from Web to Mobile and desktop applications" in err
    assert "Allow public client flows" not in err


def test_other_device_code_failures_get_no_public_client_hint():
    def setup(app):
        app.device_result = {"error": "expired_token", "error_description": "AADSTS70020"}

    _code, _out, err, _ = run(["--server", SERVER], discovery(target()), setup)

    assert "AADSTS70020" in err
    assert "public client" not in err


def test_logout_forgets_the_accounts_of_that_tenant_only():
    def setup(app):
        app.accounts = [
            {"username": "a@other.example", "home_account_id": f"x.{OTHER_TENANT}"},
            {"username": "dev@corp.example", "home_account_id": f"y.{TENANT}"},
        ]

    def setup_tokens(app):
        setup(app)
        app.token_cache.id_tokens = [(f"x.{OTHER_TENANT}", OTHER_TENANT), (f"y.{TENANT}", TENANT)]

    code, out, _err, _ = run(["--server", SERVER, "--logout"], discovery(target()), setup_tokens)

    assert (code, out) == (0, "")
    app = FakeApp.instances[0]
    assert app.removed == [app.accounts[1]]
    assert app.device_flows == 0


def test_the_server_can_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("AIDOME_SERVER", SERVER)
    code, out, _err, opener = run(["--format", "raw"], discovery(target()))

    assert (code, out) == (0, "aid_pat_fixture")
    assert opener.urls == [
        f"{SERVER}/.well-known/aidome-client.json",
        f"{SERVER}{cli.EXCHANGE_PATH}",
    ]


def test_a_guest_signed_in_to_the_tenant_is_reused_and_logged_out():
    guest = {"username": "partner@home.example", "home_account_id": f"g.{OTHER_TENANT}"}

    def setup(app):
        app.accounts = [guest]
        app.token_cache.id_tokens = [(guest["home_account_id"], TENANT)]
        app.silent_result = {"access_token": "eyJ.guest", "expires_in": 3000}

    code, out, _err, _ = run(["--server", SERVER, "--format", "raw"], discovery(target()), setup)
    assert (code, out) == (0, "aid_pat_fixture")
    assert FakeApp.instances[-1].device_flows == 0

    code, _out, _err, _ = run(["--server", SERVER, "--logout"], discovery(target()), setup)
    assert code == 0
    assert FakeApp.instances[-1].removed == [guest]


SECOND_APP = "9d8c7b6a-5f4e-4d3c-8b2a-1f0e9d8c7b6a"


def test_two_apps_in_one_tenant_are_told_apart_by_client_id():
    second = target(client_id=SECOND_APP, scopes=[f"{SECOND_APP}/.default"])
    doc = discovery(target(), second)
    issuer = target()["issuer"]

    code, _out, err, _ = run(["--server", SERVER, "--issuer", issuer], doc)
    assert code == 1
    assert "--client-id" in err and SECOND_APP in err

    code, _out, _err, _ = run(
        ["--server", SERVER, "--issuer", issuer, "--client-id", SECOND_APP], doc
    )
    assert code == 0
    assert FakeApp.instances[-1].client_id == SECOND_APP

    code, _out, _err, _ = run(["--server", SERVER, "--client-id", SECOND_APP], doc)
    assert code == 0
    assert FakeApp.instances[-1].client_id == SECOND_APP


def test_the_china_cloud_authority_is_accepted():
    china = target(issuer=f"https://login.chinacloudapi.cn/{TENANT}/v2.0")

    code, _out, _err, _ = run(["--server", SERVER], discovery(china))

    assert code == 0
    assert FakeApp.instances[-1].authority == f"https://login.chinacloudapi.cn/{TENANT}"


def test_a_discovery_document_that_is_not_an_object_is_refused():
    code, out, err, _ = run(["--server", SERVER], ["not", "an", "object"])

    assert code == 1
    assert out == ""
    assert "not a JSON discovery document" in err


def test_with_a_browser_entra_signs_in_there_instead_of_with_a_device_code():
    argv = ["--server", SERVER, "--username", "dev@corp.example"]
    code, out, err, _ = run(argv, discovery(target()), browser=lambda url: True)

    assert code == 0
    assert out == "aid_pat_fixture"
    assert "Opening your browser" in err
    app = FakeApp.instances[0]
    assert app.device_flows == 0
    scopes, kwargs = app.interactive_calls[0]
    assert scopes == [f"{CLIENT}/.default"]
    assert kwargs["login_hint"] == "dev@corp.example"
    assert kwargs["timeout"] == 300


def test_a_cached_account_still_signs_in_silently_when_a_browser_is_there():
    def setup(app):
        app.accounts = [{"username": "dev@corp.example", "home_account_id": f"y.{TENANT}"}]
        app.silent_result = {"access_token": "eyJ.silent", "expires_in": 3000}

    code, out, _err, _ = run(
        ["--server", SERVER], discovery(target()), setup, browser=lambda url: True
    )

    assert code == 0
    assert out == "aid_pat_fixture"
    assert FakeApp.instances[0].interactive_calls == []


def test_device_code_flag_skips_the_browser():
    code, out, err, _ = run(
        ["--server", SERVER, "--device-code"], discovery(target()), browser=lambda url: True
    )

    assert code == 0
    assert out == "aid_pat_fixture"
    assert "enter ABCD" in err
    assert FakeApp.instances[0].interactive_calls == []


def test_a_failed_browser_sign_in_says_which_redirect_uri_to_register():
    def setup(app):
        app.interactive_result = {
            "error": "access_denied",
            "error_description": "AADSTS50011: The redirect URI does not match.",
        }

    code, out, err, _ = run(
        ["--server", SERVER], discovery(target()), setup, browser=lambda url: True
    )

    assert code == 1
    assert out == ""
    assert "AADSTS50011" in err
    assert "http://localhost" in err
    assert "--device-code" in err


# An issuer the server does not list, named with --issuer and --client-id.

ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"


def test_an_issuer_the_server_does_not_list_signs_in_with_the_client_id_given():
    code, out, err, _ = run(
        ["--server", SERVER, "--issuer", ISSUER + "/", "--client-id", CLIENT],
        discovery(),
        browser=object(),
    )

    assert (code, out) == (0, "aid_pat_fixture"), err
    app = FakeApp.instances[-1]
    assert app.client_id == CLIENT
    assert app.authority == f"https://login.microsoftonline.com/{TENANT}"
    assert app.interactive_calls[0][0] == [f"{CLIENT}/.default"]


def test_scopes_given_on_the_command_line_replace_the_entra_default():
    code, _out, err, _ = run(
        [
            "--server",
            SERVER,
            "--issuer",
            ISSUER,
            "--client-id",
            CLIENT,
            "--scopes",
            "api://aidome-gateway/.default",
        ],
        discovery(),
        browser=object(),
    )

    assert code == 0, err
    assert FakeApp.instances[-1].interactive_calls[0][0] == ["api://aidome-gateway/.default"]


def test_an_issuer_the_server_lists_keeps_the_server_s_scopes():
    code, _out, err, _ = run(
        ["--server", SERVER, "--issuer", ISSUER, "--client-id", CLIENT, "--scopes", "x/.default"],
        discovery(target()),
        browser=object(),
    )

    assert code == 0, err
    assert FakeApp.instances[-1].interactive_calls[0][0] == [f"{CLIENT}/.default"]


def test_an_issuer_the_server_does_not_list_needs_a_client_id():
    code, out, err, _ = run(
        ["--server", SERVER, "--issuer", ISSUER],
        discovery(
            target(
                issuer=f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0",
                tenant_id=OTHER_TENANT,
            )
        ),
    )

    assert (code, out) == (1, "")
    assert "offers no sign-in for issuer" in err and "--client-id" in err
    assert FakeApp.instances == []


@pytest.mark.parametrize(
    "issuer",
    [
        "https://login.microsoftonline.com/common/v2.0",
        f"https://login.microsoftonline.com/{TENANT}",
        f"http://login.microsoftonline.com/{TENANT}/v2.0",
    ],
)
def test_a_named_entra_issuer_must_be_a_pinned_tenant(issuer):
    code, out, err, _ = run(
        ["--server", SERVER, "--issuer", issuer, "--client-id", CLIENT], discovery()
    )

    assert (code, out) == (1, "")
    assert "not a Microsoft Entra ID tenant" in err
    assert FakeApp.instances == []


@pytest.mark.parametrize(
    ("issuer", "provider"),
    [
        (ISSUER, "entra"),
        ("https://login.microsoftonline.us/x/v2.0", "entra"),
        ("https://accounts.google.com", "google"),
        ("https://idp.example.com/oauth2/aus1a2b3c", "okta"),
        ("https://corp.okta.com", "okta"),
        ("https://corp.oktapreview.com/oauth2/default", "okta"),
        ("https://sso.example.com/realms/corp", "keycloak"),
        ("https://sso.example.com", "oidc"),
    ],
)
def test_the_provider_of_a_named_issuer_comes_from_its_url(issuer, provider):
    assert cli.provider_for(issuer) == provider


def test_scopes_split_on_spaces_and_commas():
    assert cli.parse_scopes(" openid, profile  offline_access,") == [
        "openid",
        "profile",
        "offline_access",
    ]
    assert cli.parse_scopes(None) == []
