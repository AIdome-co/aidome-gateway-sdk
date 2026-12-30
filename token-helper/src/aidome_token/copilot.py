"""``aidome-token copilot``: send GitHub Copilot's requests through AIdome.

Copilot can be pointed at another address, but cannot add a header. This small
server on the user's own computer adds ``X-AIdome-Token`` and passes each request
on to the AIdome server, with the user's GitHub login as Copilot sent it. The
answer comes back byte for byte, as it arrives.

It listens on 127.0.0.1 only, knows three paths and one destination, follows no
redirect, and neither logs nor stores anything.
"""

from __future__ import annotations

import http.client
import http.server
import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

DEFAULT_PORT = 18193
PATHS = frozenset({"/copilot/responses", "/copilot/v1/messages", "/copilot/chat/completions"})
TOKEN_HEADER = "X-AIdome-Token"
MAX_BODY = 64 * 1024 * 1024
TIMEOUT = 600  # seconds without a byte: a model may think for minutes
_EXPIRY_MARGIN = 60
# They belong to one connection, or hold a login that is not for AIdome.
_NOT_PASSED = frozenset(
    {
        "connection",
        "content-length",
        "cookie",
        "host",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "set-cookie",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


class SignInEnded(Exception):
    """No AIdome token without the user."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry both logins to another host."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


class Tokens:
    """The user's AIdome token, renewed shortly before it ends."""

    def __init__(self, renew: Callable[[], tuple[str, float]]) -> None:
        self._renew = renew
        self._lock = threading.Lock()
        self._token = ""
        self._expires_on = 0.0

    def get(self) -> str:
        with self._lock:
            if self._expires_on - _EXPIRY_MARGIN <= time.time():
                self._token, self._expires_on = self._renew()
            return self._token


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        port: int,
        base: str,
        tokens: Tokens,
        opener: Callable[..., Any],
        renew_hint: str,
    ) -> None:
        self.base = base
        self.tokens = tokens
        self.opener = opener
        self.renew_hint = renew_hint
        super().__init__(("127.0.0.1", port), Handler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Print nothing: a traceback could show a request."""


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60  # for a client that stops in the middle of a request
    server: Server

    def log_message(self, format: str, *args: Any) -> None:
        """Log nothing."""

    def _refuse(self, status: int, code: str, message: str) -> None:
        body = json.dumps({"error": {"message": message, "type": code, "code": code}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _from_this_computer(self) -> bool:
        """False for a web page: its browser names it, or the host it asked for."""
        port = self.server.server_address[1]
        origin = self.headers.get("Origin", "")
        return self.headers.get_all("Host") in (
            [f"127.0.0.1:{port}"],
            [f"localhost:{port}"],
        ) and not origin.lower().startswith(("http:", "https:", "null"))

    def do_GET(self) -> None:
        # Copilot asks for a model list first and goes on without one.
        self.close_connection = True
        self._refuse(404, "not_found", "Not available through AIdome.")

    def do_POST(self) -> None:
        self.close_connection = True
        target = urlsplit(self.path)
        if not self._from_this_computer():
            return self._refuse(403, "forbidden", "Only for programs on this computer.")
        if target.path not in PATHS:
            return self._refuse(404, "not_found", "Not available through AIdome.")
        if len(self.headers.get_all("Authorization") or []) != 1:
            return self._refuse(400, "login_missing", "Sign in to Copilot and try again.")
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or "Transfer-Encoding" in self.headers:
            return self._refuse(411, "length_required", "The request has no length.")
        if int(length) > MAX_BODY:
            return self._refuse(413, "too_large", "The request is too large.")
        body = self.rfile.read(int(length))
        if len(body) != int(length):
            return None
        try:
            token = self.server.tokens.get()
        except SignInEnded:
            # 400, because a 401 is about the GitHub login.
            return self._refuse(400, "aidome_sign_in_ended", self.server.renew_hint)

        headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() not in _NOT_PASSED and not name.lower().startswith("x-aidome-")
        }
        headers[TOKEN_HEADER] = token
        url = f"{self.server.base}/v1{target.path}"
        if target.query:
            url += f"?{target.query}"
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            response = self.server.opener(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                exc.close()
                return self._unreachable()
            response = exc  # an error answer is passed on like any other
        except (OSError, http.client.HTTPException):
            return self._unreachable()
        with response:
            self._pass_on(response)
        return None

    def _unreachable(self) -> None:
        self._refuse(502, "aidome_unreachable", "The AIdome server could not be reached.")

    def _pass_on(self, response: Any) -> None:
        self.send_response_only(response.status)
        for name, value in response.headers.items():
            if name.lower() not in _NOT_PASSED:
                self.send_header(name, value)
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while chunk := response.read1(65536):
                self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk))
        except (OSError, http.client.HTTPException):
            return  # without the end mark, so Copilot sees that the answer was cut
        if response.length:  # read1 reports a cut answer as its end
            return
        self.wfile.write(b"0\r\n\r\n")
