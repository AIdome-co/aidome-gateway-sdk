import io
import socket
import webbrowser

import pytest

from aidome_token import loopback

AUTHORIZE = "https://sso.example.com/realms/corp/protocol/openid-connect/auth"
ISSUER = "https://sso.example.com/realms/corp"


def wait(browser, port=0, **kwargs):
    err = io.StringIO()
    try:
        return loopback.wait_for_code(
            AUTHORIZE,
            {"client_id": "aidome-cli", "scope": "openid"},
            issuer=ISSUER,
            browser=browser,
            stderr=err,
            port=port,
            **kwargs,
        ), err.getvalue()
    finally:
        browser.join()


def test_s256_matches_the_rfc_7636_example():
    # RFC 7636, Appendix B: published test values, not secrets.
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"  # pragma: allowlist secret
    challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # pragma: allowlist secret
    assert loopback.s256(verifier) == challenge


def test_each_pkce_pair_is_fresh_and_within_the_rfc_length():
    first, second = loopback.pkce_pair(), loopback.pkce_pair()
    assert first[0] != second[0]
    assert 43 <= len(first[0]) <= 128
    assert first[1] == loopback.s256(first[0])


def test_the_browser_gets_a_pkce_request_and_the_code_comes_back(fake_browser):
    browser = fake_browser({"code": "the-code"})

    (code, redirect_uri, verifier), err = wait(browser)

    assert code == "the-code"
    sent = browser.params
    assert sent["response_type"] == "code"
    assert sent["client_id"] == "aidome-cli"
    assert sent["scope"] == "openid"
    assert sent["code_challenge_method"] == "S256"
    assert sent["code_challenge"] == loopback.s256(verifier)
    assert sent["redirect_uri"] == redirect_uri
    assert redirect_uri.startswith("http://127.0.0.1:")
    assert redirect_uri.endswith("/callback")
    assert len(sent["state"]) >= 32
    assert browser.urls[0].startswith(AUTHORIZE + "?")
    assert "You are signed in" in browser.pages[0]
    assert browser.urls[0] in err  # for when the browser does not open


def test_the_code_never_reaches_stderr_or_the_page(fake_browser, capfd):
    browser = fake_browser({"code": "secret-code-123"})

    _result, err = wait(browser)

    assert "secret-code-123" not in err
    assert "secret-code-123" not in browser.pages[0]
    assert "secret-code-123" not in capfd.readouterr().err  # http.server's request log


def test_a_redirect_with_another_state_is_ignored(fake_browser):
    browser = fake_browser({"code": "forged", "state": "not-ours"}, {"code": "real"})

    (code, _uri, _verifier), _err = wait(browser)

    assert code == "real"
    assert browser.statuses == [400, 200]


def test_another_path_is_ignored(fake_browser):
    browser = fake_browser({"code": "x", "_path": "/favicon.ico"}, {"code": "real"})

    (code, _uri, _verifier), _err = wait(browser)

    assert browser.statuses == [404, 200]
    assert code == "real"


def test_an_error_from_the_identity_provider_fails_without_echoing_it_to_the_page(fake_browser):
    browser = fake_browser({"error": "access_denied", "error_description": "<b>User said no</b>"})

    with pytest.raises(loopback.BrowserSignInError, match="User said no"):
        wait(browser)
    browser.join()
    assert browser.statuses == [400]
    assert "Sign-in failed" in browser.pages[0]
    assert "User said no" not in browser.pages[0]


def test_an_answer_from_another_issuer_is_refused(fake_browser):
    browser = fake_browser({"code": "c", "iss": "https://evil.example.com"})

    with pytest.raises(loopback.BrowserSignInError, match="another issuer"):
        wait(browser)


def test_an_answer_naming_this_issuer_is_accepted(fake_browser):
    browser = fake_browser({"code": "c", "iss": ISSUER + "/"})

    (code, _uri, _verifier), _err = wait(browser)

    assert code == "c"


def test_an_answer_without_a_code_fails(fake_browser):
    browser = fake_browser({"session_state": "x"})

    with pytest.raises(loopback.BrowserSignInError, match="no code"):
        wait(browser)


def test_no_answer_times_out_and_says_what_to_do(fake_browser):
    browser = fake_browser(None)
    ticks = iter([0, 0, 301])

    with pytest.raises(loopback.BrowserSignInError) as exc:
        wait(browser, timeout=300, clock=lambda: next(ticks))

    message = str(exc.value)
    assert "within 5 minutes" in message
    assert "--device-code" in message
    assert "http://127.0.0.1:" in message


def test_a_taken_port_is_reported_as_such(fake_browser):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        browser = fake_browser()
        with pytest.raises(loopback.PortInUse):
            wait(browser, port=taken.getsockname()[1])
    assert browser.urls == []


def test_it_listens_on_the_loopback_interface_only(fake_browser, monkeypatch):
    bound = []
    real_init = loopback._Server.__init__

    def spy(self, address, handler):
        bound.append(address)
        real_init(self, address, handler)

    monkeypatch.setattr(loopback._Server, "__init__", spy)
    wait(fake_browser())

    assert bound == [("127.0.0.1", 0)]


def test_the_production_redirect_is_the_one_admins_register():
    assert loopback.REDIRECT_PORT == 53682
    assert loopback.REDIRECT_PATH == "/callback"
    assert loopback.REDIRECT_HOST == "127.0.0.1"


def ok():
    return object()


def no_browser():
    raise webbrowser.Error("none")


@pytest.mark.parametrize(
    ("environ", "platform", "get", "expected"),
    [
        ({"DISPLAY": ":0"}, "linux", ok, True),
        ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", ok, True),
        ({"WSL_DISTRO_NAME": "Ubuntu"}, "linux", ok, True),
        ({}, "linux", ok, False),
        ({}, "darwin", ok, True),
        ({}, "win32", ok, True),
        ({"DISPLAY": ":0", "SSH_CONNECTION": "10.0.0.1 22 10.0.0.2 22"}, "linux", ok, False),
        ({"SSH_TTY": "/dev/pts/0"}, "darwin", ok, False),
        ({}, "darwin", no_browser, False),
    ],
)
def test_a_browser_is_used_only_where_it_can_reach_this_machine(environ, platform, get, expected):
    assert loopback.can_open_browser(environ, platform, get) is expected
