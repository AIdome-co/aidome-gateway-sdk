"""Sign in to the AIdome AI Gateway with your company's identity provider.

``aidome-token --server https://<your-aidome-server> --format raw`` prints a
token for the gateway on stdout and nothing else, so a tool can read it as its
API key. Sign-in prompts go to stderr.

The server's public discovery document (``/.well-known/aidome-client.json``)
names the identity providers it trusts, the client to sign in as and the
scopes. Microsoft Entra ID signs in through MSAL (``gateway_auth.entra``);
Google Workspace, Okta and Keycloak through a standard device-code flow
(``gateway_auth.oidc``, see ``oidc``). The first run signs in in the browser,
or with a device code where no browser can be opened (over SSH) or with
``--device-code``; later runs reuse or refresh the cached sign-in until the
session ends.

When the server does not list an issuer, ``--issuer`` with ``--client-id``
(and ``--scopes`` where the defaults do not fit) names it instead, so an admin
can hand out the whole command, for example through MDM. The gateway still
accepts only tokens from issuers it trusts.

When the discovery document links an ``oauth_client`` profile (the shared
public client the server registers for coding tools), that client is offered
too, with the callback port the profile names.

``aidome-token setup`` signs in once and then writes the Codex, OpenCode 2.x,
Goose, Hermes and Claude Code settings that run this command (see ``configure``).
``aidome-token copilot`` sends GitHub Copilot's requests through AIdome (see ``copilot``).
"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import re
import shlex
import ssl
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TextIO
from urllib.parse import urlparse

from aidome_token import configure, copilot, loopback, oidc

DISCOVERY_PATH = "/.well-known/aidome-client.json"
CACHE_FILE_NAME = "msal_token_cache.bin"
INSECURE_FLAG = "--insecure-skip-tls-verify"  # the name kubectl and kubelogin use

# Public-cloud and sovereign-cloud Entra sign-in hosts.
ENTRA_LOGIN_HOSTS = frozenset(
    {
        "login.microsoftonline.com",
        "login.microsoftonline.us",
        "login.partner.microsoftonline.cn",
        "login.chinacloudapi.cn",
    }
)
_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_OKTA_DOMAINS = (".okta.com", ".oktapreview.com", ".okta-emea.com")
# The loopback redirect a shared public client registers (RFC 8252, section 7.3).
_LOOPBACK_CALLBACK = re.compile(r"^http://127\.0\.0\.1:(\d{4,5})/callback$")


class SignInError(Exception):
    """A failure to report on stderr; never carries a token."""


def _server_base(server: str) -> str:
    base = (server or "").strip().rstrip("/")
    parsed = urlparse(base)
    if not parsed.scheme or not parsed.hostname:
        raise SignInError(
            f"--server must be a URL such as https://<your-aidome-server>, not {server!r}."
        )
    if parsed.scheme == "http" and parsed.hostname not in _LOCAL_HOSTS:
        raise SignInError("--server must use https (plain http is accepted only for localhost).")
    if parsed.scheme not in ("https", "http"):
        raise SignInError("--server must use https.")
    return base


def fetch_discovery(base: str, opener: Callable[..., Any]) -> dict[str, Any]:
    request = urllib.request.Request(base + DISCOVERY_PATH, headers={"Accept": "application/json"})
    try:
        with opener(request, timeout=15) as response:
            doc = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SignInError(f"{base}{DISCOVERY_PATH} answered HTTP {exc.code}.") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        hint = ""
        if isinstance(reason, ssl.SSLCertVerificationError):
            hint = (
                " This machine does not trust the certificate. Install its CA certificate "
                f"here or, for a test server, pass {INSECURE_FLAG} to skip the check for "
                f"{base} only."
            )
        raise SignInError(f"Could not reach {base}: {reason}.{hint}") from None
    except ValueError:
        raise SignInError(f"{base}{DISCOVERY_PATH} is not a JSON discovery document.") from None
    if not isinstance(doc, dict):
        raise SignInError(f"{base}{DISCOVERY_PATH} is not a JSON discovery document.")
    return doc


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlparse(url)
    return parsed.scheme, (parsed.hostname or "").lower(), parsed.port


def insecure_opener(base: str, *handlers: Any) -> Callable[..., Any]:
    """``urlopen`` without the TLS certificate check for the server at ``base``.

    Any other origin, such as the identity provider or one ``base`` redirects
    to, is still checked.
    """
    unchecked = ssl.create_default_context()
    unchecked.check_hostname = False
    unchecked.verify_mode = ssl.CERT_NONE

    class Handler(urllib.request.HTTPSHandler):
        def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
            context = unchecked if _origin(req.full_url) == _origin(base) else None
            return self.do_open(http.client.HTTPSConnection, req, context=context)

    return urllib.request.build_opener(Handler(), *handlers).open


def oauth_client_target(profile: Any) -> dict[str, Any] | None:
    """A sign-in target from the server's shared public client, or None.

    Only a public client with PKCE (S256), the authorization code flow, an
    https issuer and a ``127.0.0.1`` callback is used. An Entra ID issuer is
    left to the ``entra`` list, which signs in through MSAL.
    """
    if not isinstance(profile, dict):
        return None
    issuer = str(profile.get("issuer") or "").strip().rstrip("/")
    client_id = profile.get("client_id")
    scopes = profile.get("scopes")
    callback = _LOOPBACK_CALLBACK.match(str(profile.get("redirect_uri") or ""))
    if (
        urlparse(issuer).scheme != "https"
        or not isinstance(client_id, str)
        or not client_id.strip()
        or not isinstance(scopes, list)
        or not all(isinstance(scope, str) and scope for scope in scopes)
        or not callback
        or not 1024 <= int(callback[1]) <= 65535
        or profile.get("response_type") != "code"
        or profile.get("code_challenge_method") != "S256"
        or profile.get("token_endpoint_auth_method") != "none"
    ):
        return None
    provider = provider_for(issuer)
    if provider == "entra":
        return None
    return {
        "provider": provider,
        "issuer": issuer,
        "client_id": client_id.strip(),
        "scopes": scopes,
        "redirect_port": int(callback[1]),
    }


def with_oauth_client(
    base: str, doc: dict[str, Any], opener: Callable[..., Any], stderr: TextIO
) -> dict[str, Any]:
    """``doc`` with the shared public client it links added to ``gateway_auth.oidc``.

    The profile is read only from the server's own origin. A missing or
    unusable profile leaves ``doc`` as it is, so the other targets still work.
    """
    auth = doc.get("gateway_auth")
    if not isinstance(auth, dict):
        return doc
    link = auth.get("oauth_client")
    if not isinstance(link, str) or not link:
        return doc
    if _origin(link) != _origin(base):
        print(
            f"aidome-token: ignoring the sign-in client at {link}: it is not on {base}.",
            file=stderr,
        )
        return doc
    request = urllib.request.Request(link, headers={"Accept": "application/json"})
    try:
        with opener(request, timeout=15) as response:
            profile = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:  # 404: the server has no approved client right now
            print(f"aidome-token: {link} answered HTTP {exc.code}.", file=stderr)
        return doc
    except (urllib.error.URLError, OSError, ValueError):
        print(f"aidome-token: could not read the sign-in client at {link}.", file=stderr)
        return doc
    target = oauth_client_target(profile)
    if target is None:
        if isinstance(profile, dict) and provider_for(str(profile.get("issuer") or "")) != "entra":
            print(f"aidome-token: ignoring the sign-in client at {link}.", file=stderr)
        return doc
    listed = [e for e in auth.get("oidc") or [] if isinstance(e, dict)]
    same = (target["issuer"], target["client_id"])
    if any(
        (str(e.get("issuer") or "").rstrip("/"), str(e.get("client_id") or "")) == same
        for e in listed
    ):
        return doc
    return {**doc, "gateway_auth": {**auth, "oidc": [*listed, target]}}


def _describe(entry: dict[str, Any]) -> str:
    client = entry.get("client_id") or ", ".join(entry.get("scopes") or []) or "?"
    return f"{entry.get('issuer')}  ({entry.get('provider')}, client {client})"


def _targets(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Every sign-in target, each tagged with its ``provider``."""
    auth = (doc or {}).get("gateway_auth") or {}
    entra = [dict(e, provider="entra") for e in auth.get("entra") or [] if isinstance(e, dict)]
    others = [e for e in auth.get("oidc") or [] if isinstance(e, dict)]
    return entra + others


def provider_for(issuer: str) -> str:
    """The provider of an issuer named on the command line, read from its URL."""
    parsed = urlparse(issuer)
    path = parsed.path or ""
    if (parsed.hostname or "").lower() in ENTRA_LOGIN_HOSTS:
        return "entra"
    if issuer == oidc.GOOGLE_ISSUER:
        return "google"
    if path.startswith("/oauth2/") or (parsed.hostname or "").lower().endswith(_OKTA_DOMAINS):
        # An Okta host without /oauth2/<id> is the org authorization server,
        # which the Okta checks then refuse with the reason.
        return "okta"
    if "/realms/" in path:
        return "keycloak"
    return "oidc"


def configured_target(issuer: str, client_id: str, scopes: list[str]) -> dict[str, Any]:
    """A sign-in target from ``--issuer``, ``--client-id`` and ``--scopes``.

    It goes through the same checks as one the server lists: an Entra issuer
    must be a pinned tenant, the others must match their provider's form.
    """
    issuer = issuer.strip().rstrip("/")
    client_id = client_id.strip()
    target: dict[str, Any] = {
        "issuer": issuer,
        "client_id": client_id,
        "provider": provider_for(issuer),
    }
    if target["provider"] == "entra":
        target["tenant_id"] = urlparse(issuer).path.strip("/").split("/")[0]
        # The scope Core lists when the gateway app signs in as itself.
        scopes = scopes or [f"{client_id}/.default"]
    if scopes:
        target["scopes"] = scopes
    return target


def parse_scopes(value: str | None) -> list[str]:
    return [s for s in re.split(r"[\s,]+", value or "") if s]


def select_target(
    base: str,
    doc: dict[str, Any],
    issuer: str | None,
    client_id: str | None = None,
    scopes: list[str] | None = None,
) -> dict[str, Any]:
    entries = _targets(doc)
    if issuer:
        wanted = issuer.strip().rstrip("/")
        matching = [e for e in entries if str(e.get("issuer", "")).rstrip("/") == wanted]
        if not matching and client_id and client_id.strip():
            return configured_target(wanted, client_id, scopes or [])
        if not matching:
            raise SignInError(
                f"{base} offers no sign-in for issuer {issuer}. To sign in there anyway, "
                "also pass --client-id with the app your AIdome admin gives you."
            )
        entries = matching
    if not entries:
        raise SignInError(
            f"{base} does not offer single sign-on for the gateway. Ask your AIdome "
            "admin to add a trusted issuer, or for the --issuer and --client-id to "
            "sign in with, or use a personal access token."
        )
    if client_id:
        wanted_client = client_id.strip().lower()
        same_client = [e for e in entries if str(e.get("client_id") or "").lower() == wanted_client]
        if same_client:
            entries = same_client
    if len(entries) > 1:
        listed = "\n  ".join(_describe(e) for e in entries)
        raise SignInError(
            f"{base} offers several sign-in targets; choose one with --issuer "
            f"and, when an issuer lists several apps, --client-id:\n  {listed}"
        )
    target: dict[str, Any] = entries[0]
    return target


def authority_for(target: dict[str, Any]) -> str:
    """The tenant-pinned authority, refusing anything but an Entra tenant."""
    issuer = str(target.get("issuer") or "").strip().rstrip("/")
    tenant = str(target.get("tenant_id") or "").strip().lower()
    parsed = urlparse(issuer)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or host not in ENTRA_LOGIN_HOSTS
        or not _GUID.match(tenant)
        or issuer.lower() != f"https://{host}/{tenant}/v2.0"
    ):
        raise SignInError(
            f"The sign-in issuer {issuer!r} is not a Microsoft Entra ID tenant; "
            "refusing to sign in."
        )
    return f"https://{host}/{tenant}"


def _tenant_accounts(app: Any, tenant: str, username: str | None) -> list[dict[str, Any]]:
    """Cached accounts signed in to ``tenant``: members, and B2B guests whose
    home tenant differs, both found through their account record for that tenant."""
    accounts = app.get_accounts(username=username) if username else app.get_accounts()
    signed_in = {
        str(record.get("home_account_id", "")).lower()
        for record in app.token_cache.search("Account", query={"realm": tenant})
    }
    suffix = "." + tenant
    return [
        a
        for a in accounts
        if str(a.get("home_account_id", "")).lower() in signed_in
        or str(a.get("home_account_id", "")).lower().endswith(suffix)
    ]


# Entra ID answers AADSTS7000218 when it takes the app for a confidential client
# and wants a secret this public client never has: for device code when "Allow
# public client flows" is off, for the browser when http://localhost is a Web
# redirect URI rather than a mobile and desktop one.
_CONFIDENTIAL_CLIENT = "AADSTS7000218"


def _is_confidential_client_error(result: dict[str, Any]) -> bool:
    codes = result.get("error_codes")
    return (isinstance(codes, list) and 7000218 in codes) or _CONFIDENTIAL_CLIENT in str(
        result.get("error_description") or ""
    )


def acquire(
    app: Any,
    scopes: list[str],
    tenant: str,
    username: str | None,
    stderr: TextIO,
    interactive: bool = False,
    prompt: bool = True,
) -> dict[str, Any]:
    for account in _tenant_accounts(app, tenant, username):
        silent: dict[str, Any] | None = app.acquire_token_silent(scopes, account=account)
        if silent and "access_token" in silent:
            return silent
    if not prompt:
        raise SignInError(oidc.SIGN_IN_ENDED)
    if interactive:
        # MSAL listens on http://localhost:<any port>, which Entra ID matches
        # against a registered http://localhost.
        signed_in: dict[str, Any] | None = app.acquire_token_interactive(
            scopes,
            login_hint=username,
            timeout=loopback.TIMEOUT,
            on_before_launching_ui=lambda **_: print(
                "Opening your browser to sign in.", file=stderr, flush=True
            ),
        )
        if not signed_in or "access_token" not in signed_in:
            failed = signed_in or {}
            detail = failed.get("error_description") or failed.get("error") or ""
            if _is_confidential_client_error(failed):
                raise SignInError(
                    f"Sign-in in the browser failed. {detail} Ask your AIdome admin to move "
                    "the http://localhost redirect URI of this app registration from Web to "
                    "Mobile and desktop applications."
                )
            raise SignInError(
                f"Sign-in in the browser failed. {detail} If the browser showed a redirect "
                "URI error, ask your AIdome admin to add http://localhost as a mobile and "
                "desktop redirect URI, or run with --device-code."
            )
        return signed_in
    flow = app.initiate_device_flow(scopes=scopes)
    if "user_code" not in flow:
        raise SignInError(
            "Could not start a device-code sign-in: "
            f"{flow.get('error_description') or flow.get('error') or 'unknown error'}"
        )
    print(flow["message"], file=stderr, flush=True)
    result: dict[str, Any] | None = app.acquire_token_by_device_flow(flow)
    if not result or "access_token" not in result:
        failed = result or {}
        detail = failed.get("error_description") or failed.get("error") or ""
        if _is_confidential_client_error(failed):
            raise SignInError(
                f"Sign-in failed. {detail} Ask your AIdome admin to set Allow public client "
                "flows to Yes (Authentication, Advanced settings) on this app registration, "
                "or sign in in a browser on this machine."
            )
        raise SignInError(f"Sign-in failed. {detail}".strip())
    return result


def default_cache_path(name: str = CACHE_FILE_NAME) -> str:
    if sys.platform.startswith("win"):
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        root = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(root, "aidome-token", name)


def build_token_cache(path: str, stderr: TextIO, extensions: Any = None) -> Any:
    """An encrypted MSAL cache (Keychain, DPAPI, libsecret), or an owner-only
    file where no keyring is available (headless Linux)."""
    if extensions is None:
        import msal_extensions

        extensions = msal_extensions
    return extensions.PersistedTokenCache(build_persistence(path, stderr, extensions))


def build_persistence(path: str, stderr: TextIO, extensions: Any = None) -> Any:
    """Encrypted storage at ``path``, or an owner-only file without a keyring."""
    if extensions is None:
        import msal_extensions

        extensions = msal_extensions

    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    try:
        persistence = extensions.build_encrypted_persistence(path)
        if os.path.exists(path):
            persistence.load()
        else:
            persistence.save("{}")
    except Exception:  # no keyring on this machine
        print(
            "aidome-token: no OS keyring available; caching the sign-in in "
            f"{path} (readable only by you).",
            file=stderr,
        )
        persistence = extensions.FilePersistence(path)
        if not os.path.exists(path):
            persistence.save("{}")
        os.chmod(path, 0o600)
    return persistence


AppFactory = Callable[[str, str], Any]


def _add_insecure_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        INSECURE_FLAG,
        action="store_true",
        help="For test servers: do not check the TLS certificate of --server. Anyone on the "
        "network can then pose as it. The identity provider's certificate is still checked.",
    )


def _default_app_factory(stderr: TextIO) -> AppFactory:
    def factory(client_id: str, authority: str) -> Any:
        import msal

        return msal.PublicClientApplication(
            client_id,
            authority=authority,
            token_cache=build_token_cache(default_cache_path(), stderr),
        )

    return factory


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aidome-token",
        description=(
            "Sign in to the AIdome AI Gateway with Microsoft Entra ID, Google Workspace, "
            "Okta or Keycloak and print a token for it."
        ),
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("AIDOME_SERVER"),
        help="Your AIdome server, e.g. https://<your-aidome-server> (or set AIDOME_SERVER).",
    )
    parser.add_argument(
        "--format",
        choices=("raw", "json", "headers"),
        default="raw",
        help="raw: the token alone (default); json: token, type and expiry; headers: a JSON "
        f"object with the {copilot.TOKEN_HEADER} header.",
    )
    parser.add_argument(
        "--issuer",
        help="The issuer to use when the server offers several, or one it does not list "
        "(with --client-id).",
    )
    parser.add_argument(
        "--client-id",
        help="The app (client) ID to sign in as, if the server names none. With --issuer, "
        "signs in at an issuer the server does not list.",
    )
    parser.add_argument(
        "--scopes",
        help="For an issuer the server does not list: the scopes to request, separated by "
        "spaces or commas. Default: <client-id>/.default for Entra ID, else the provider's.",
    )
    parser.add_argument(
        "--username", help="Entra ID: the cached account to use when you have several."
    )
    parser.add_argument(
        "--device-code",
        action="store_true",
        help="Sign in with a code entered on another device instead of opening a browser "
        "(the default where no browser can be opened, such as over SSH).",
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="Fail when you have to sign in again, instead of asking you to.",
    )
    parser.add_argument("--logout", action="store_true", help="Forget the cached sign-in.")
    _add_insecure_flag(parser)
    return parser


def main(
    argv: list[str] | None = None,
    *,
    opener: Callable[..., Any] | None = None,
    app_factory: AppFactory | None = None,
    oidc_store: oidc.TokenStore | None = None,
    sleep: Callable[[float], None] = time.sleep,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    find_browser: Callable[[], loopback.Browser | None] = loopback.system_browser,
    machine: configure.Machine | None = None,
) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["setup"]:

        def sign_in(helper_args: list[str]) -> int:
            return main(
                helper_args,
                opener=opener,
                app_factory=app_factory,
                oidc_store=oidc_store,
                sleep=sleep,
                stdout=io.StringIO(),  # the token stays in this process
                stderr=stderr,
                find_browser=find_browser,
            )

        return setup_main(argv[1:], sign_in, machine or configure.Machine.current(), stdout, stderr)
    if argv[:1] == ["copilot"]:

        def get_token(helper_args: list[str], out: TextIO) -> int:
            return main(
                helper_args,
                opener=opener,
                app_factory=app_factory,
                oidc_store=oidc_store,
                sleep=sleep,
                stdout=out,
                stderr=stderr,
                find_browser=find_browser,
            )

        return copilot_main(argv[1:], get_token, stderr)
    args = _parser().parse_args(argv)
    browser = None if args.device_code else find_browser()
    try:
        if not args.server:
            raise SignInError("--server is required (or set AIDOME_SERVER).")
        base = _server_base(args.server)
        if args.insecure_skip_tls_verify:
            print(
                f"aidome-token: warning: not checking the TLS certificate of {base}.", file=stderr
            )
            opener = opener or insecure_opener(base)
        opener = opener or urllib.request.urlopen
        doc = fetch_discovery(base, opener)
        doc = with_oauth_client(base, doc, opener, stderr)
        target = select_target(base, doc, args.issuer, args.client_id, parse_scopes(args.scopes))
        client_id = str(target.get("client_id") or args.client_id or "").strip()
        if not client_id:
            raise SignInError(
                f"{base} does not name the app to sign in as. Pass --client-id with "
                "the application (client) ID your AIdome admin gives you."
            )
        if target["provider"] != "entra":
            return _sign_in_oidc(
                target, client_id, args, opener, oidc_store, sleep, stdout, stderr, browser
            )
        authority = authority_for(target)
        scopes = [s for s in target.get("scopes") or [] if isinstance(s, str) and s]
        if not scopes:
            raise SignInError(f"{base} names no scope to request.")
        tenant = authority.rsplit("/", 1)[1]
        app = (app_factory or _default_app_factory(stderr))(client_id, authority)

        if args.logout:
            for account in _tenant_accounts(app, tenant, args.username):
                app.remove_account(account)
            return 0

        result = acquire(
            app, scopes, tenant, args.username, stderr, browser is not None, not args.no_prompt
        )
    except SignInError as exc:
        print(f"aidome-token: {exc}", file=stderr)
        return 1

    expires_on = int(time.time()) + int(result.get("expires_in") or 0)
    return _print(result["access_token"], expires_on, args.format, stdout)


def _setup_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aidome-token setup",
        description=(
            "Sign in once, then set up Codex, OpenCode 2.x, Goose, Hermes and Claude Code "
            "to use the AIdome AI Gateway. Each tool then runs aidome-token itself and renews the "
            "token on its own. Changed files are copied to <file>.aidome-backup-<time> first."
        ),
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("AIDOME_SERVER"),
        help="Your AIdome server, e.g. https://<your-aidome-server> (or set AIDOME_SERVER).",
    )
    parser.add_argument(
        "--model",
        help="A model ID your AIdome administrator enabled. Required without --own-login. With "
        "it, only Claude Code uses it: Codex takes its models from your ChatGPT plan.",
    )
    parser.add_argument("--issuer", help="Google Workspace, Okta or Keycloak: the issuer.")
    parser.add_argument("--client-id", help="Google Workspace, Okta or Keycloak: the client ID.")
    parser.add_argument("--scopes", help="Scopes to request, if your administrator gives you any.")
    parser.add_argument(
        "--tool",
        action="append",
        choices=configure.TOOLS,
        help="Set up only this tool (repeat for several). Default: every one installed.",
    )
    parser.add_argument(
        "--own-login",
        action="store_true",
        help="Codex and Claude Code only: keep your ChatGPT or Claude login, so your company's "
        "plan pays, and send the AIdome token next to it. Your administrator has to turn this on.",
    )
    parser.add_argument(
        "--no-sign-in",
        action="store_true",
        help="Write the settings without signing in first (for scripts that run before "
        "the user signs in, such as MDM).",
    )
    _add_insecure_flag(parser)
    return parser


def _helper_args(parser: argparse.ArgumentParser, args: argparse.Namespace, base: str) -> list[str]:
    """The sign-in flags to run ``aidome-token`` with."""
    if args.scopes and not args.issuer:
        parser.error("--scopes goes with --issuer and --client-id.")
    helper = ["--server", base]
    for flag, value in (
        ("--issuer", args.issuer),
        ("--client-id", args.client_id),
        ("--scopes", args.scopes),
    ):
        if value:
            helper += [flag, value]
    if args.insecure_skip_tls_verify:
        helper.append(INSECURE_FLAG)
    return helper


def _copilot_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aidome-token copilot",
        description=(
            "Run a small server on this computer that sends GitHub Copilot's requests through "
            "AIdome, with your own GitHub login. It runs until you stop it."
        ),
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("AIDOME_SERVER"),
        help="Your AIdome server, e.g. https://<your-aidome-server> (or set AIDOME_SERVER).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=copilot.DEFAULT_PORT,
        help="The port on 127.0.0.1, as in Copilot's managed settings (default %(default)s).",
    )
    parser.add_argument("--issuer", help="As for aidome-token.")
    parser.add_argument("--client-id", help="As for aidome-token.")
    parser.add_argument("--scopes", help="As for aidome-token.")
    _add_insecure_flag(parser)
    return parser


def copilot_main(
    argv: list[str], get_token: Callable[[list[str], TextIO], int], stderr: TextIO
) -> int:
    parser = _copilot_parser()
    args = parser.parse_args(argv)
    if not args.server:
        parser.error("--server is required (or set AIDOME_SERVER).")
    try:
        base = _server_base(args.server)
    except SignInError as exc:
        print(f"aidome-token: {exc}", file=stderr)
        return 1
    helper = _helper_args(parser, args, base)

    # Sign in now, while the user is here. Later runs only renew.
    if get_token(helper, io.StringIO()) != 0:
        return 1

    def renew() -> tuple[str, float]:
        out = io.StringIO()
        if get_token([*helper, "--no-prompt", "--format", "json"], out) != 0:
            raise copilot.SignInEnded
        body = json.loads(out.getvalue())
        return body["access_token"], body["expires_on"]

    if args.insecure_skip_tls_verify:
        opener = insecure_opener(base, copilot.NoRedirect())
    else:
        opener = urllib.request.build_opener(copilot.NoRedirect()).open
    try:
        server = copilot.Server(
            args.port,
            base,
            copilot.Tokens(renew),
            opener,
            "AIdome could not renew your sign-in. Run this in a terminal and try again: "
            f"{configure.HELPER} {shlex.join([*helper, '--format', 'json'])}",
        )
    except (OSError, OverflowError) as exc:
        print(f"aidome-token: could not listen on 127.0.0.1:{args.port}: {exc}.", file=stderr)
        return 1
    print(
        f"aidome-token: Copilot goes through {base}. Listening on "
        f"http://127.0.0.1:{server.server_address[1]}/copilot",
        file=stderr,
        flush=True,
    )
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


def setup_main(
    argv: list[str],
    sign_in: Callable[[list[str]], int],
    machine: configure.Machine,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    parser = _setup_parser()
    args = parser.parse_args(argv)
    if not args.server:
        parser.error("--server is required (or set AIDOME_SERVER).")
    if args.own_login:
        if set(args.tool or ()) - set(configure.OWN_LOGIN_TOOLS):
            parser.error("--own-login works with codex and claude only.")
    elif not args.model:
        parser.error("--model is required, except with --own-login.")
    try:
        base = _server_base(args.server)
    except SignInError as exc:
        print(f"aidome-token: {exc}", file=stderr)
        return 1
    helper = [*_helper_args(parser, args, base), "--format", "raw"]

    if not args.no_sign_in:
        # The tools give the helper a few seconds at most, so sign in now, while
        # the user is here to open the browser or enter a code.
        print("aidome-token: signing in before setting up your tools.", file=stderr)
        if sign_in(helper) != 0:
            print("aidome-token: sign-in failed, so no tool was changed.", file=stderr)
            return 1

    # The tools run it in the background, where nobody expects a browser to open.
    background = [*helper, "--no-prompt"] if args.own_login else helper
    results = configure.configure(
        machine, base, args.model or "", background, args.tool, own_login=args.own_login
    )
    marks = {"done": "ok", "skipped": "--", "failed": "!!"}
    for r in results:
        print(f"  {marks[r.status]} {r.tool:9} {r.detail}", file=stdout)
        if r.backup:
            print(f"     {'':9} the old file is now {r.backup}", file=stdout)
    if args.own_login and any(r.tool == "claude" and r.status == "done" for r in results):
        for name in configure.CLAUDE_CREDENTIALS:
            if machine.environ.get(name):
                print(
                    f"aidome-token: {name} is set in this terminal. Claude Code sends it in "
                    "place of your Claude login, so remove it from your environment.",
                    file=stderr,
                )
    google = bool(args.issuer) and provider_for(args.issuer.strip().rstrip("/")) == "google"
    if google or machine.environ.get(oidc.CLIENT_SECRET_ENV):
        # A tool that starts without it only says that the command failed.
        print(
            f"aidome-token: set {oidc.CLIENT_SECRET_ENV} in your profile, not only in this "
            "terminal. Your tools need it to renew the token with Google.",
            file=stderr,
        )
    if not any(r.status == "done" for r in results):
        print("aidome-token: no tool was set up.", file=stderr)
        return 1
    if args.insecure_skip_tls_verify:
        print(
            f"aidome-token: {INSECURE_FLAG} covers aidome-token only. Your tools connect to "
            f"{base} themselves and refuse it until they trust its certificate.",
            file=stderr,
        )
    return 1 if any(r.status == "failed" for r in results) else 0


def _print(token: str, expires_on: int, fmt: str, stdout: TextIO) -> int:
    if fmt == "json":
        # expires_on for Azure CLI compatibility, expires_in for tools that cache
        # by seconds left (Hermes), token and expires_at for OpenCode.
        body = {
            "access_token": token,
            "token": token,
            "token_type": "Bearer",
            "expires_on": expires_on,
            "expires_in": max(0, expires_on - int(time.time())),
            "expires_at": datetime.fromtimestamp(expires_on, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        json.dump(body, stdout)
        stdout.write("\n")
    elif fmt == "headers":
        json.dump({copilot.TOKEN_HEADER: token}, stdout)
    else:
        stdout.write(token)
    stdout.flush()
    return 0


def _sign_in_oidc(
    target: dict[str, Any],
    client_id: str,
    args: argparse.Namespace,
    opener: Callable[..., Any],
    store: oidc.TokenStore | None,
    sleep: Callable[[float], None],
    stdout: TextIO,
    stderr: TextIO,
    browser: loopback.Browser | None = None,
) -> int:
    try:
        if store is None:
            path = default_cache_path(oidc.CACHE_FILE_NAME)
            store = oidc.TokenStore(build_persistence(path, stderr))
        result = oidc.sign_in(
            target,
            client_id,
            opener=opener,
            store=store,
            stderr=stderr,
            client_secret=os.environ.get(oidc.CLIENT_SECRET_ENV) or None,
            logout=args.logout,
            sleep=sleep,
            browser=browser,
            prompt=not args.no_prompt,
        )
    except oidc.OIDCError as exc:
        print(f"aidome-token: {exc}", file=stderr)
        return 1
    if result is None:
        return 0
    return _print(result["token"], result["expires_on"], args.format, stdout)


if __name__ == "__main__":
    sys.exit(main())
