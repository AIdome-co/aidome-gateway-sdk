"""Browser sign-in: authorization code with PKCE on a loopback redirect.

The helper opens the identity provider's sign-in page in the user's browser and
waits on ``http://127.0.0.1:53682/callback`` for the code (RFC 8252, section
7.3), bound to the loopback interface only. PKCE (RFC 7636, S256) ties the code
to this run, ``state`` rejects a redirect this run did not start, and ``iss``,
when the provider sends it, must be the issuer signed in at (RFC 9207).

The port is fixed because Okta matches a loopback redirect URI with its port;
Keycloak and Entra ID accept any port. 53682 is the port rclone's sign-in uses.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sys
import time
import webbrowser
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, TextIO
from urllib.parse import parse_qs, urlencode, urlparse

REDIRECT_HOST = "127.0.0.1"
REDIRECT_PORT = 53682
REDIRECT_PATH = "/callback"
# How long to wait for the browser, as long as a device code usually lasts.
TIMEOUT = 300

Browser = Callable[[str], bool]

_DONE_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>aidome-token</title>"
    b"<p>You are signed in. You can close this tab and return to the terminal.</p>"
)
_FAILED_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>aidome-token</title>"
    b"<p>Sign-in failed. The terminal says why.</p>"
)


class BrowserSignInError(Exception):
    """A failure to report on stderr; never carries a code or a token."""


class PortInUse(BrowserSignInError):
    """The redirect port is taken, so the browser cannot hand the code back."""


def can_open_browser(
    environ: Mapping[str, str] | None = None,
    platform: str = sys.platform,
    get: Callable[[], Any] = webbrowser.get,
) -> bool:
    """Whether a browser on this machine can reach this machine's loopback."""
    environ = os.environ if environ is None else environ
    if environ.get("SSH_CONNECTION") or environ.get("SSH_TTY"):
        return False  # a browser would open on another machine, or not at all
    if (
        platform.startswith("linux")
        and not environ.get("DISPLAY")
        and not environ.get("WAYLAND_DISPLAY")
        and not environ.get("WSL_DISTRO_NAME")
    ):
        return False
    try:
        get()
    except webbrowser.Error:
        return False
    return True


def system_browser() -> Browser | None:
    """``webbrowser.open`` where a browser can be opened, else None."""
    return webbrowser.open if can_open_browser() else None


def s256(verifier: str) -> str:
    """The S256 code challenge for ``verifier`` (RFC 7636, section 4.2)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def pkce_pair() -> tuple[str, str]:
    """A fresh code verifier (86 characters of 43-128) and its challenge."""
    verifier = secrets.token_urlsafe(64)
    return verifier, s256(verifier)


class _Server(HTTPServer):
    expected_state: str
    issuer: str
    result: dict[str, str] | None = None


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        url = urlparse(self.path)
        if url.path != REDIRECT_PATH:
            self._answer(404, b"")
            return
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if query.get("state") != self.server.expected_state:
            # Not from this run: ignore it and keep waiting for the real one.
            self._answer(400, _FAILED_PAGE)
            return
        if "iss" in query and query["iss"].rstrip("/") != self.server.issuer:
            self.server.result = {"error": f"the answer came from another issuer, {query['iss']}"}
        elif "error" in query:
            self.server.result = {"error": query.get("error_description") or query["error"]}
        elif query.get("code"):
            self.server.result = {"code": query["code"]}
        else:
            self.server.result = {"error": "the answer carried no code"}
        self._answer(200 if "code" in self.server.result else 400, self._page())

    def _page(self) -> bytes:
        return _DONE_PAGE if self.server.result and "code" in self.server.result else _FAILED_PAGE

    def _answer(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass  # the request line carries the code; never log it


def wait_for_code(
    authorization_endpoint: str,
    params: dict[str, str],
    *,
    issuer: str,
    browser: Browser,
    stderr: TextIO,
    port: int = REDIRECT_PORT,
    timeout: float = TIMEOUT,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[str, str, str]:
    """``(code, redirect_uri, code_verifier)`` from a sign-in in the browser.

    ``params`` holds the client's own authorization request parameters
    (``client_id``, ``scope``); this adds the redirect, PKCE and state.
    """
    try:
        server = _Server((REDIRECT_HOST, port), _Handler)
    except OSError as exc:
        raise PortInUse(f"Could not listen on {REDIRECT_HOST}:{port}: {exc.strerror}.") from None
    with server:
        redirect_uri = f"http://{REDIRECT_HOST}:{server.server_port}{REDIRECT_PATH}"
        verifier, challenge = pkce_pair()
        server.expected_state = secrets.token_urlsafe(32)
        server.issuer = issuer
        query = {
            **params,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": server.expected_state,
        }
        url = authorization_endpoint + ("&" if "?" in authorization_endpoint else "?")
        url += urlencode(query)
        print(
            f"Opening your browser to sign in. If it does not open, visit:\n{url}",
            file=stderr,
            flush=True,
        )
        browser(url)
        deadline = clock() + timeout
        server.timeout = 1
        while server.result is None and clock() < deadline:
            try:
                server.handle_request()
            except OSError:  # a browser that dropped the connection
                continue
        result = server.result
    if result is None:
        raise BrowserSignInError(
            f"No answer from the browser within {int(timeout // 60)} minutes. If the "
            "browser showed a redirect URI error, ask your AIdome admin to register "
            f"{redirect_uri}, or run with --device-code."
        )
    if "error" in result:
        raise BrowserSignInError(f"Sign-in failed. {result['error'][:300]}")
    return result["code"], redirect_uri, verifier
