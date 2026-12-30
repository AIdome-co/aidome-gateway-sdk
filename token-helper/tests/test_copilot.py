import http.client
import http.server
import io
import json
import threading
import time
import urllib.request

import pytest

from aidome_token import cli, copilot

SERVER = "https://aidome.example.com"
LOGIN = "Bearer github_pat_SYNTHETIC"
PATH = "/copilot/chat/completions"
SSE = [b"data: one\n\n", b"data: two\n\n"]


class AIdome(http.server.BaseHTTPRequestHandler):
    """Stands in for the AIdome server."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.path, self.headers, body))
        self.server.answer(self)


def stream(handler):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("X-Request-Id", "r1")
    handler.send_header("Set-Cookie", "a=b")
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    for part in SSE:
        handler.wfile.write(b"%x\r\n%b\r\n" % (len(part), part))
    handler.wfile.write(b"0\r\n\r\n")


def serve(server):
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server


@pytest.fixture
def aidome():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), AIdome)
    server.seen, server.answer = [], stream
    yield serve(server)
    server.shutdown()
    server.server_close()


@pytest.fixture
def proxy(aidome):
    """The helper, with a token that is always valid."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), copilot.NoRedirect()).open
    server = copilot.Server(
        0,
        f"http://127.0.0.1:{aidome.server_address[1]}",
        copilot.Tokens(lambda: ("aidome-token-1", time.time() + 3600)),
        opener,
        "Run aidome-token.",
    )
    yield serve(server)
    server.shutdown()
    server.server_close()


def send(server, path=PATH, method="POST", body=b'{"a":  1}', **headers):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    headers = {"Authorization": LOGIN, **{k.replace("_", "-"): v for k, v in headers.items()}}
    connection.request(method, path, body, {k: v for k, v in headers.items() if v is not None})
    return connection.getresponse()


@pytest.mark.parametrize("path", sorted(copilot.PATHS))
def test_a_request_goes_to_aidome_with_both_logins(proxy, aidome, path):
    response = send(proxy, f"{path}?x=1", X_Other="kept", Cookie="c", X_AIdome_Token="forged")
    assert (response.status, response.read()) == (200, b"".join(SSE))
    assert response.headers["X-Request-Id"] == "r1"
    assert response.headers["Set-Cookie"] is None
    [(sent_path, headers, body)] = aidome.seen
    assert (sent_path, body) == (f"/v1{path}?x=1", b'{"a":  1}')
    assert headers["Authorization"] == LOGIN
    assert headers.get_all("X-AIdome-Token") == ["aidome-token-1"]
    assert headers["X-Other"] == "kept"
    assert headers["Cookie"] is None


def test_each_part_of_an_answer_arrives_at_once(proxy, aidome):
    first_read = threading.Event()

    def slow(handler):
        handler.send_response(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        handler.wfile.write(b"3\r\none\r\n")
        assert first_read.wait(5)
        handler.wfile.write(b"3\r\ntwo\r\n0\r\n\r\n")

    aidome.answer = slow
    response = send(proxy)
    assert response.read1() == b"one"
    first_read.set()
    assert response.read() == b"two"


@pytest.mark.parametrize("chunked", [True, False])
def test_a_cut_answer_does_not_look_complete(proxy, aidome, chunked):
    def cut(handler):
        handler.send_response(200)
        if chunked:
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            handler.wfile.write(b"3\r\none\r\n")
        else:
            handler.send_header("Content-Length", "99")
            handler.end_headers()
            handler.wfile.write(b"one")
        handler.close_connection = True

    aidome.answer = cut
    with pytest.raises(http.client.IncompleteRead):
        send(proxy).read()


def test_an_error_answer_is_passed_on(proxy, aidome):
    def refuse(handler):
        handler.send_response(400)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        handler.wfile.write(b"no")

    aidome.answer = refuse
    response = send(proxy)
    assert (response.status, response.read()) == (400, b"no")


def test_a_redirect_is_not_followed(proxy, aidome):
    def redirect(handler):
        handler.send_response(307)
        handler.send_header("Location", "https://elsewhere.example.com/")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    aidome.answer = redirect
    assert send(proxy).status == 502
    assert len(aidome.seen) == 1


@pytest.mark.parametrize(
    "request_, status",
    [
        ({"path": "/copilot/models"}, 404),
        ({"path": "/copilot/../v1/models"}, 404),
        ({"path": "/copilot/v1/models", "method": "GET", "body": None}, 404),
        ({"Authorization": None}, 400),
        ({"Host": "rebound.example.com"}, 403),
        ({"Origin": "https://page.example.com"}, 403),
        ({"Origin": "null"}, 403),
        ({"Content_Length": "x"}, 411),
        ({"Content_Length": str(copilot.MAX_BODY + 1)}, 413),
    ],
)
def test_nothing_else_is_passed_on(proxy, aidome, request_, status):
    assert send(proxy, **request_).status == status
    assert aidome.seen == []


def test_aidome_cannot_be_reached(proxy):
    proxy.base = "http://127.0.0.1:1"
    response = send(proxy)
    assert response.status == 502
    assert b"could not be reached" in response.read()


def test_copilot_shows_what_to_do_when_the_sign_in_ended(proxy, aidome):
    def ended():
        raise copilot.SignInEnded

    proxy.tokens = copilot.Tokens(ended)
    response = send(proxy)
    assert response.status == 400
    assert json.loads(response.read())["error"]["message"] == "Run aidome-token."
    assert aidome.seen == []


def test_the_token_is_renewed_shortly_before_it_ends():
    calls = []

    def renew():
        calls.append(1)
        return f"t{len(calls)}", time.time() + (30 if len(calls) == 1 else 3600)

    tokens = copilot.Tokens(renew)
    assert [tokens.get(), tokens.get(), tokens.get()] == ["t1", "t2", "t2"]


def test_it_listens_on_this_computer_only(proxy):
    assert proxy.server_address[0] == "127.0.0.1"


# --- the command ---------------------------------------------------------------------


def run(monkeypatch, argv, code=0):
    """``aidome-token copilot`` with a server that answers one question and stops."""
    calls, servers = [], []

    def get_token(args, out):
        calls.append(args)
        out.write(json.dumps({"access_token": "t", "expires_on": 9}))
        return code

    class Fake(copilot.Server):
        def serve_forever(self, poll_interval=0.5):
            servers.append(self)
            raise KeyboardInterrupt

    monkeypatch.setattr(copilot, "Server", Fake)
    err = io.StringIO()
    return cli.copilot_main(argv, get_token, err), calls, servers, err.getvalue()


def test_the_command_signs_in_first_and_then_only_renews(monkeypatch):
    argv = ["--server", SERVER + "/", "--port", "0", "--issuer", "https://i", "--client-id", "c"]
    code, calls, [server], err = run(monkeypatch, argv)
    flags = ["--server", SERVER, "--issuer", "https://i", "--client-id", "c"]
    assert code == 0
    assert calls == [flags]
    assert server.base == SERVER
    assert "/copilot" in err
    assert server.tokens.get() == "t"
    assert calls[1] == [*flags, "--no-prompt", "--format", "json"]
    assert "aidome-token --server" in server.renew_hint


def test_the_command_stops_when_the_sign_in_fails(monkeypatch):
    code, _, servers, _ = run(monkeypatch, ["--server", SERVER], code=1)
    assert (code, servers) == (1, [])


def test_the_command_says_when_the_port_is_taken(monkeypatch, aidome):
    port = str(aidome.server_address[1])
    code, _, servers, err = run(monkeypatch, ["--server", SERVER, "--port", port])
    assert (code, servers) == (1, [])
    assert f"could not listen on 127.0.0.1:{port}" in err


def test_the_command_refuses_plain_http(monkeypatch):
    code, calls, _, err = run(monkeypatch, ["--server", "http://aidome.example.com"])
    assert (code, calls) == (1, [])
    assert "https" in err
