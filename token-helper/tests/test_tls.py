"""``--insecure-skip-tls-verify``, against real HTTPS servers with a self-signed certificate."""

import datetime
import io
import ipaddress
import json
import shlex
import ssl
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from test_cli import FakeApp, discovery, target
from test_configure import SERVER, machine, run_setup
from test_oidc import Persistence

from aidome_token import cli, oidc

FLAG = "--insecure-skip-tls-verify"


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "aidome test server")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("tls") / "server.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    return path


@pytest.fixture
def https_server(certificate, monkeypatch):
    """Starts servers that answer JSON from ``routes``; a string redirects there."""
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    running = []

    def start(routes):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                server.paths.append(self.path)
                answer = routes[self.path]
                body = json.dumps(answer).encode()
                self.send_response(302 if isinstance(answer, str) else 200)
                if isinstance(answer, str):
                    self.send_header("Location", answer)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *args):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass  # a client that refuses the certificate hangs up

        server = Server(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate)
        # The handshake runs in the request's own thread, on its first read.
        server.socket = context.wrap_socket(
            server.socket, server_side=True, do_handshake_on_connect=False
        )
        server.paths = []
        server.url = f"https://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        running.append(server)
        return server

    yield start
    for server in running:
        server.shutdown()
        server.server_close()


def run(argv):
    FakeApp.instances = []
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        argv,
        app_factory=lambda client_id, authority: FakeApp(client_id, authority=authority),
        oidc_store=oidc.TokenStore(Persistence()),
        sleep=lambda seconds: None,
        stdout=out,
        stderr=err,
        find_browser=lambda: None,
    )
    return code, out.getvalue(), err.getvalue()


def test_an_untrusted_certificate_is_refused_and_the_error_says_what_to_do(https_server):
    server = https_server({cli.DISCOVERY_PATH: discovery(target())})
    code, out, err = run(["--server", server.url])
    assert (code, out, server.paths) == (1, "", [])
    assert "certificate" in err.lower()
    assert "Install its CA certificate" in err
    assert FLAG in err


def test_the_flag_signs_in_and_warns_every_time(https_server):
    server = https_server({cli.DISCOVERY_PATH: discovery(target())})
    code, out, err = run(["--server", server.url, FLAG])
    assert code == 0
    assert out and "\n" not in out  # still the token alone
    assert f"warning: not checking the TLS certificate of {server.url}." in err


def test_other_errors_do_not_suggest_the_flag():
    def opener(request, timeout):
        raise urllib.error.URLError("no route")

    with pytest.raises(cli.SignInError) as exc:
        cli.fetch_discovery(SERVER, opener)
    assert FLAG not in str(exc.value)


def identity_provider(routes, url):
    """Adds a Keycloak realm with device-code sign-in at ``url`` to ``routes``."""
    issuer = f"{url}/realms/corp"
    routes.update(
        {
            "/realms/corp/.well-known/openid-configuration": {
                "issuer": issuer,
                "device_authorization_endpoint": f"{issuer}/device",
                "token_endpoint": f"{issuer}/token",
            },
            "/realms/corp/device": {
                "device_code": "dev-123",
                "user_code": "WDJB-MJHT",
                "verification_uri": issuer,
            },
            "/realms/corp/token": {"access_token": "the-token", "expires_in": 300},
        }
    )
    return issuer


def test_a_keycloak_on_the_server_itself_is_covered(https_server):
    routes = {cli.DISCOVERY_PATH: {}}
    server = https_server(routes)
    issuer = identity_provider(routes, server.url)
    argv = ["--server", server.url, "--issuer", issuer, "--client-id", "tools", FLAG]
    code, out, _ = run(argv)
    assert (code, out) == (0, "the-token")


def test_an_identity_provider_elsewhere_is_still_checked(https_server):
    routes = {}
    idp = https_server(routes)
    issuer = identity_provider(routes, idp.url)
    server = https_server({cli.DISCOVERY_PATH: {}})
    argv = ["--server", server.url, "--issuer", issuer, "--client-id", "tools", FLAG]
    code, out, err = run(argv)
    assert (code, out) == (1, "")
    assert "CERTIFICATE_VERIFY_FAILED" in err
    assert server.paths == [cli.DISCOVERY_PATH]
    assert idp.paths == []


def test_a_redirect_to_another_host_is_still_checked(https_server):
    other = https_server({cli.DISCOVERY_PATH: discovery(target())})
    server = https_server({cli.DISCOVERY_PATH: other.url + cli.DISCOVERY_PATH})
    code, out, _ = run(["--server", server.url, FLAG])
    assert (code, out) == (1, "")
    assert server.paths == [cli.DISCOVERY_PATH]
    assert other.paths == []


def test_setup_signs_in_and_writes_every_tool_with_the_flag(tmp_path):
    code, calls, _, err, m = run_setup(tmp_path, ["--server", SERVER, "--model", "m", FLAG])
    args = ["--server", SERVER, FLAG, "--format", "raw"]
    assert code == 0
    assert calls == [args]
    assert f"{FLAG} covers aidome-token only" in err
    for path in (
        ".codex/config.toml",
        ".config/opencode/opencode.json",
        ".config/goose/custom_providers/aidome.json",
        ".hermes/config.yaml",
        ".claude/settings.json",
    ):
        assert FLAG in (m.home / path).read_text(), path
    claude = json.loads((m.home / ".claude/settings.json").read_text())
    assert shlex.split(claude["apiKeyHelper"]) == ["aidome-token", *args]


def test_setup_without_the_flag_says_and_writes_nothing_about_it(tmp_path):
    _, _, _, err, m = run_setup(tmp_path, ["--server", SERVER, "--model", "m"])
    assert FLAG not in err
    assert FLAG not in (m.home / ".codex/config.toml").read_text()


def test_setup_signs_in_at_a_server_with_an_untrusted_certificate(https_server, tmp_path):
    """The whole command: setup, a real TLS connection, then the files."""
    server = https_server({cli.DISCOVERY_PATH: discovery(target())})
    m = machine(tmp_path)
    for flags, expected in (([], 1), ([FLAG], 0)):
        err = io.StringIO()
        code = cli.main(
            ["setup", "--server", server.url, "--model", "m", *flags],
            app_factory=lambda client_id, authority: FakeApp(client_id, authority=authority),
            stdout=io.StringIO(),
            stderr=err,
            find_browser=lambda: None,
            machine=m,
        )
        assert code == expected, err.getvalue()
        assert (m.home / ".codex/config.toml").exists() is (expected == 0)
