"""Sign in to the AIdome AI Gateway with Microsoft Entra ID.

``aidome-token --server https://<your-aidome-server> --format raw`` prints an
Entra access token for the gateway on stdout and nothing else, so a tool can
read it as its API key. Sign-in prompts go to stderr.

The server's public discovery document (``/.well-known/aidome-client.json``)
names the tenant, the client to sign in as and the scope. The first run signs
in with a device code; later runs refresh silently from the token cache until
the Entra session ends.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, TextIO
from urllib.parse import urlparse

DISCOVERY_PATH = "/.well-known/aidome-client.json"
CACHE_FILE_NAME = "msal_token_cache.bin"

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
        raise SignInError(f"Could not reach {base}: {reason}.") from None
    except ValueError:
        raise SignInError(f"{base}{DISCOVERY_PATH} is not a JSON discovery document.") from None
    if not isinstance(doc, dict):
        raise SignInError(f"{base}{DISCOVERY_PATH} is not a JSON discovery document.")
    return doc


def _describe(entry: dict[str, Any]) -> str:
    client = entry.get("client_id") or ", ".join(entry.get("scopes") or []) or "?"
    return f"{entry.get('issuer')}  (client {client})"


def select_target(
    base: str, doc: dict[str, Any], issuer: str | None, client_id: str | None = None
) -> dict[str, Any]:
    entries = ((doc or {}).get("gateway_auth") or {}).get("entra") or []
    entries = [e for e in entries if isinstance(e, dict)]
    if not entries:
        raise SignInError(
            f"{base} does not offer Microsoft Entra ID sign-in. Ask your AIdome "
            "admin to add an Entra ID trusted issuer, or use a personal access token."
        )
    if issuer:
        wanted = issuer.strip().rstrip("/")
        entries = [e for e in entries if str(e.get("issuer", "")).rstrip("/") == wanted]
        if not entries:
            raise SignInError(f"{base} offers no Entra sign-in for issuer {issuer}.")
    if client_id:
        wanted_client = client_id.strip().lower()
        same_client = [e for e in entries if str(e.get("client_id") or "").lower() == wanted_client]
        if same_client:
            entries = same_client
    if len(entries) > 1:
        listed = "\n  ".join(_describe(e) for e in entries)
        raise SignInError(
            f"{base} offers several Entra sign-in targets; choose one with --issuer "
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
            f"The server's sign-in issuer {issuer!r} is not a Microsoft Entra ID tenant; "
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


def acquire(
    app: Any, scopes: list[str], tenant: str, username: str | None, stderr: TextIO
) -> dict[str, Any]:
    for account in _tenant_accounts(app, tenant, username):
        silent: dict[str, Any] | None = app.acquire_token_silent(scopes, account=account)
        if silent and "access_token" in silent:
            return silent
    flow = app.initiate_device_flow(scopes=scopes)
    if "user_code" not in flow:
        raise SignInError(
            "Could not start a device-code sign-in: "
            f"{flow.get('error_description') or flow.get('error') or 'unknown error'}"
        )
    print(flow["message"], file=stderr, flush=True)
    result: dict[str, Any] | None = app.acquire_token_by_device_flow(flow)
    if not result or "access_token" not in result:
        detail = (result or {}).get("error_description") or (result or {}).get("error") or ""
        raise SignInError(f"Sign-in failed. {detail}".strip())
    return result


def default_cache_path() -> str:
    if sys.platform.startswith("win"):
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        root = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(root, "aidome-token", CACHE_FILE_NAME)


def build_token_cache(path: str, stderr: TextIO, extensions: Any = None) -> Any:
    """An encrypted MSAL cache (Keychain, DPAPI, libsecret), or an owner-only
    file where no keyring is available (headless Linux)."""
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
    return extensions.PersistedTokenCache(persistence)


AppFactory = Callable[[str, str], Any]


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
            "Sign in to the AIdome AI Gateway with Microsoft Entra ID and print an access token."
        ),
    )
    parser.add_argument(
        "--server",
        default=os.environ.get("AIDOME_SERVER"),
        help="Your AIdome server, e.g. https://<your-aidome-server> (or set AIDOME_SERVER).",
    )
    parser.add_argument(
        "--format",
        choices=("raw", "json"),
        default="raw",
        help="raw: the token alone (default); json: token, type and expiry.",
    )
    parser.add_argument("--issuer", help="The Entra issuer to use when the server offers several.")
    parser.add_argument(
        "--client-id", help="The app (client) ID to sign in as, if the server names none."
    )
    parser.add_argument("--username", help="The cached account to use when you have several.")
    parser.add_argument(
        "--logout", action="store_true", help="Forget this tenant's cached sign-in."
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    opener: Callable[..., Any] | None = None,
    app_factory: AppFactory | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    args = _parser().parse_args(argv)
    try:
        if not args.server:
            raise SignInError("--server is required (or set AIDOME_SERVER).")
        base = _server_base(args.server)
        doc = fetch_discovery(base, opener or urllib.request.urlopen)
        target = select_target(base, doc, args.issuer, args.client_id)
        authority = authority_for(target)
        client_id = str(target.get("client_id") or args.client_id or "").strip()
        if not client_id:
            raise SignInError(
                f"{base} does not name the app to sign in as. Pass --client-id with "
                "the application (client) ID your AIdome admin gives you."
            )
        scopes = [s for s in target.get("scopes") or [] if isinstance(s, str) and s]
        if not scopes:
            raise SignInError(f"{base} names no scope to request.")
        tenant = authority.rsplit("/", 1)[1]
        app = (app_factory or _default_app_factory(stderr))(client_id, authority)

        if args.logout:
            for account in _tenant_accounts(app, tenant, args.username):
                app.remove_account(account)
            return 0

        result = acquire(app, scopes, tenant, args.username, stderr)
    except SignInError as exc:
        print(f"aidome-token: {exc}", file=stderr)
        return 1

    if args.format == "json":
        expires_on = int(time.time()) + int(result.get("expires_in") or 0)
        json.dump(
            {
                "access_token": result["access_token"],
                "token_type": "Bearer",
                "expires_on": expires_on,
            },
            stdout,
        )
        stdout.write("\n")
    else:
        stdout.write(result["access_token"])
    stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
