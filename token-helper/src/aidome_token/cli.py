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
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import json
import os
import re
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TextIO
from urllib.parse import urljoin, urlparse

from aidome_token import configure, loopback, oidc

DISCOVERY_PATH = "/.well-known/aidome-client.json"
EXCHANGE_PATH = "/api/client/v1/cli/exchange/"
CACHE_FILE_NAME = "msal_token_cache.bin"
PAT_CACHE_PREFIX = "gateway-pat-"
DEVICE_ID_FILE_NAME = "device_id"
PAT_REUSE_MIN_SECONDS = 3600
DEFAULT_CLIENT_NAME = "aidome-token"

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


class DiscoveryNotFound(SignInError):
    """Discovery is absent; callers may use explicitly configured legacy inputs."""


class DiscoveryUnavailable(SignInError):
    """Discovery could not be reached; callers may use explicit legacy inputs."""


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
        if exc.code == 404:
            raise DiscoveryNotFound(f"{base}{DISCOVERY_PATH} answered HTTP 404.") from None
        raise SignInError(f"{base}{DISCOVERY_PATH} answered HTTP {exc.code}.") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise DiscoveryUnavailable(f"Could not reach {base}: {reason}.") from None
    except ValueError:
        raise SignInError(f"{base}{DISCOVERY_PATH} is not a JSON discovery document.") from None
    if not isinstance(doc, dict):
        raise SignInError(f"{base}{DISCOVERY_PATH} is not a JSON discovery document.")
    return doc


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


def _open_without_redirect(request: urllib.request.Request, timeout: int) -> Any:
    return urllib.request.build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    port = parsed.port or (443 if scheme == "https" else 80 if scheme == "http" else None)
    return scheme, (parsed.hostname or "").lower(), port


def exchange_token(
    base: str,
    provider_token: str,
    provider_expires_in: int,
    opener: Callable[..., Any],
    stderr: TextIO,
    client_name: str,
    device_id: str,
) -> tuple[str, int, bool]:
    """Exchange an IdP token without following redirects; offline use stays brief."""
    url = base + EXCHANGE_PATH
    request = urllib.request.Request(
        url,
        data=json.dumps({"client_name": client_name, "device_id": device_id}).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {provider_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with opener(request, timeout=15) as response:
            status = response.getcode() if hasattr(response, "getcode") else 200
            if status is not None and 300 <= status < 400:
                raise SignInError(
                    "AIdome token exchange redirect refused; credentials were not forwarded."
                )
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            location = exc.headers.get("Location", "") if exc.headers else ""
            redirected = urljoin(url, location) if location else ""
            if redirected and _origin(redirected) != _origin(url):
                raise SignInError(
                    "AIdome token exchange redirected to another origin; "
                    "refusing to forward credentials."
                ) from None
            raise SignInError(
                "AIdome token exchange redirect refused; credentials were not forwarded."
            ) from None
        if exc.code in (401, 403):
            raise SignInError(f"AIdome rejected identity token (HTTP {exc.code})") from None
        raise SignInError(f"AIdome token exchange failed (HTTP {exc.code})") from None
    except (urllib.error.URLError, OSError):
        print(
            "aidome-token: exchange unreachable; using short-lived IdP token",
            file=stderr,
        )
        return provider_token, max(0, provider_expires_in), False
    except ValueError:
        raise SignInError("AIdome token exchange returned invalid JSON.") from None

    if (
        not isinstance(body, dict)
        or not isinstance(body.get("access_token"), str)
        or not body["access_token"]
    ):
        raise SignInError("AIdome token exchange returned an invalid response.")
    try:
        expires_in = int(body["expires_in"])
    except (KeyError, TypeError, ValueError):
        raise SignInError("AIdome token exchange returned an invalid expiry.") from None
    if expires_in < 0:
        raise SignInError("AIdome token exchange returned an invalid expiry.")
    return body["access_token"], expires_in, True


def exchange_supported(doc: dict[str, Any]) -> bool:
    """Accept the documented marker at either discovery level, plus explicit hints."""
    if doc.get("cli_exchange") is True:
        return True
    auth = doc.get("gateway_auth")
    if not isinstance(auth, dict):
        return False
    if auth.get("cli_exchange") is True or auth.get("exchange_enabled") is True:
        return True
    exchange = auth.get("exchange")
    return exchange is True or (isinstance(exchange, dict) and exchange.get("enabled") is True)


def _legacy_entra_discovery(issuer: str, client_id: str) -> dict[str, Any]:
    """Build only the pinned Entra inputs needed when legacy discovery is absent."""
    parsed = urlparse(issuer.strip().rstrip("/"))
    segments = parsed.path.strip("/").split("/")
    if len(segments) != 2 or segments[-1].lower() != "v2.0":
        raise SignInError("A 404 discovery fallback requires an Entra issuer and --client-id.")
    return {
        "gateway_auth": {
            "entra": [
                {
                    "provider": "entra",
                    "issuer": issuer,
                    "tenant_id": segments[0],
                    "client_id": client_id,
                    "scopes": [f"{client_id}/.default"],
                }
            ]
        }
    }


class _RetryingCacheLock:
    def __init__(self, path: str, extensions: Any):
        self._path = path
        self._extensions = extensions
        self._lock: Any = None

    def __enter__(self) -> _RetryingCacheLock:
        deadline = time.monotonic() + 60
        while True:
            lock = self._extensions.CrossPlatLock(self._path)
            try:
                lock.__enter__()
                self._lock = lock
                return self
            except self._extensions.LockError:
                if time.monotonic() >= deadline:
                    raise SignInError(
                        "Timed out waiting for the secure token cache lock."
                    ) from None
                time.sleep(0.25)

    def __exit__(self, *exc: Any) -> Any:
        return self._lock.__exit__(*exc)


def _cache_lock(path: str) -> Any:
    import msal_extensions

    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    return _RetryingCacheLock(path + ".lock", msal_extensions)


def pat_cache_path(base: str, client_name: str) -> str:
    key = hashlib.sha256(f"{base}\0{client_name}".encode()).hexdigest()[:24]
    return default_cache_path(f"{PAT_CACHE_PREFIX}{key}.bin")


def device_id() -> str:
    path = default_cache_path(DEVICE_ID_FILE_NAME)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with _cache_lock(path):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                value = handle.read().strip()
            if re.fullmatch(r"dev-[0-9a-f]{32}", value):
                return value
        identity = f"{socket.gethostname()}\0{getpass.getuser()}".encode()
        value = "dev-" + hashlib.sha256(identity).hexdigest()[:32]
        _write_atomic(path, value)
        return value


def _write_atomic(path: str, content: str) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".aidome-token-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _load_pat_cache(path: str, stderr: TextIO) -> dict[str, Any] | None:
    try:
        persistence = build_persistence(path, stderr, warn=False)
        value = json.loads(persistence.load())
    except Exception:
        return None
    if not isinstance(value, dict):
        return None
    token, expires_at = value.get("access_token"), value.get("expires_at")
    if not isinstance(token, str) or not token:
        return None
    if not isinstance(expires_at, int):
        return None
    return {"access_token": token, "expires_at": expires_at}


def _save_pat_cache(path: str, token: str, expires_at: int, stderr: TextIO) -> None:
    try:
        persistence = build_persistence(path, stderr, warn=False)
        serialized = json.dumps({"access_token": token, "expires_at": expires_at})
        if getattr(persistence, "is_encrypted", False):
            persistence.save(serialized)
        else:
            _write_atomic(path, serialized)
    except Exception:
        print("aidome-token: could not cache gateway token securely", file=stderr)


def _clear_pat_cache(path: str, stderr: TextIO) -> None:
    with _cache_lock(path):
        _save_pat_cache(path, "", 0, stderr)


def _cached_token(path: str, stderr: TextIO) -> tuple[str, int] | None:
    with _cache_lock(path):
        cached = _load_pat_cache(path, stderr)
    if cached is None:
        return None
    remaining = cached["expires_at"] - int(time.time())
    if remaining > PAT_REUSE_MIN_SECONDS:
        return cached["access_token"], remaining
    return None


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
) -> dict[str, Any]:
    for account in _tenant_accounts(app, tenant, username):
        silent: dict[str, Any] | None = app.acquire_token_silent(scopes, account=account)
        if silent and "access_token" in silent:
            return silent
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


def build_persistence(
    path: str, stderr: TextIO, extensions: Any = None, *, warn: bool = True
) -> Any:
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
        if warn:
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
        choices=("raw", "json"),
        default="raw",
        help="raw: the token alone (default); json: token, type and expiry.",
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
        "--client-name",
        default=os.environ.get("AIDOME_CLIENT_NAME", DEFAULT_CLIENT_NAME),
        help="Gateway client name (or set AIDOME_CLIENT_NAME); isolates token reuse per tool.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force a fresh gateway token exchange and rotate this device's token.",
    )
    parser.add_argument(
        "--logout",
        action="store_true",
        help="Forget the cached sign-in and gateway token.",
    )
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
    output: TextIO = sys.stdout if stdout is None else stdout
    errors: TextIO = sys.stderr if stderr is None else stderr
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
                stderr=errors,
                find_browser=find_browser,
            )

        return setup_main(argv[1:], sign_in, machine or configure.Machine.current(), output, errors)
    args = _parser().parse_args(argv)
    browser = None if args.device_code else find_browser()
    http = opener or urllib.request.urlopen
    try:
        if not args.server:
            raise SignInError("--server is required (or set AIDOME_SERVER).")
        if not args.client_name.strip():
            raise SignInError("--client-name must not be empty.")
        base = _server_base(args.server)
        try:
            doc = fetch_discovery(base, http)
        except (DiscoveryNotFound, DiscoveryUnavailable):
            if not args.issuer or not args.client_id:
                raise
            doc = _legacy_entra_discovery(args.issuer, args.client_id)
        doc = with_oauth_client(base, doc, http, errors)
        target = select_target(base, doc, args.issuer, args.client_id, parse_scopes(args.scopes))
        client_id = str(target.get("client_id") or args.client_id or "").strip()
        if not client_id:
            raise SignInError(
                f"{base} does not name the app to sign in as. Pass --client-id with "
                "the application (client) ID your AIdome admin gives you."
            )

        cache_path = pat_cache_path(base, args.client_name)
        if args.logout:
            _clear_pat_cache(cache_path, errors)
        force_refresh = args.refresh or os.environ.get("AIDOME_FORCE_REFRESH") == "1"
        uses_exchange = exchange_supported(doc)
        if uses_exchange and not args.logout and not force_refresh:
            cached = _cached_token(cache_path, errors)
            if cached is not None:
                return _print(cached[0], cached[1], args.format, output)

        if target["provider"] != "entra":
            result = _sign_in_oidc(
                target, client_id, args, http, oidc_store, sleep, errors, browser
            )
            if result is None:
                return 0
            provider_token = result["token"]
            provider_expires_in = max(0, int(result["expires_on"]) - int(time.time()))
        else:
            authority = authority_for(target)
            scopes = [s for s in target.get("scopes") or [] if isinstance(s, str) and s]
            if not scopes:
                raise SignInError(f"{base} names no scope to request.")
            tenant = authority.rsplit("/", 1)[1]
            app = (app_factory or _default_app_factory(errors))(client_id, authority)

            if args.logout:
                for account in _tenant_accounts(app, tenant, args.username):
                    app.remove_account(account)
                return 0

            result = acquire(app, scopes, tenant, args.username, errors, browser is not None)
            provider_token = result["access_token"]
            provider_expires_in = max(0, int(result.get("expires_in") or 0))

        if not uses_exchange:
            return _print(provider_token, provider_expires_in, args.format, output)

        cache_lock = _cache_lock(cache_path)
        with cache_lock:
            if not force_refresh:
                cached_value = _load_pat_cache(cache_path, errors)
                if cached_value is not None:
                    remaining = cached_value["expires_at"] - int(time.time())
                    if remaining > PAT_REUSE_MIN_SECONDS:
                        return _print(cached_value["access_token"], remaining, args.format, output)
            exchange_opener = opener or _open_without_redirect
            token, expires_in, is_gateway_pat = exchange_token(
                base,
                provider_token,
                provider_expires_in,
                exchange_opener,
                errors,
                args.client_name,
                device_id(),
            )
            if is_gateway_pat:
                _save_pat_cache(cache_path, token, int(time.time()) + expires_in, errors)
        return _print(token, expires_in, args.format, output)
    except (SignInError, oidc.OIDCError) as exc:
        print(f"aidome-token: {exc}", file=errors)
        return 1
    except OSError:
        print("aidome-token: could not access the secure token cache", file=errors)
        return 1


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
        "--model", required=True, help="A model ID your AIdome administrator enabled."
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
        "--no-sign-in",
        action="store_true",
        help="Write the settings without signing in first (for scripts that run before "
        "the user signs in, such as MDM).",
    )
    return parser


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
    try:
        base = _server_base(args.server)
    except SignInError as exc:
        print(f"aidome-token: {exc}", file=stderr)
        return 1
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
    helper += ["--format", "raw"]

    if not args.no_sign_in:
        # The tools give the helper a few seconds at most, so sign in now, while
        # the user is here to open the browser or enter a code.
        print("aidome-token: signing in before setting up your tools.", file=stderr)
        if sign_in(helper) != 0:
            print("aidome-token: sign-in failed, so no tool was changed.", file=stderr)
            return 1

    results = configure.configure(machine, base, args.model, helper, args.tool)
    marks = {"done": "ok", "skipped": "--", "failed": "!!"}
    for r in results:
        print(f"  {marks[r.status]} {r.tool:9} {r.detail}", file=stdout)
    if args.issuer and "accounts.google.com" in args.issuer:
        if not machine.environ.get(oidc.CLIENT_SECRET_ENV):
            print(
                f"aidome-token: set {oidc.CLIENT_SECRET_ENV} in your profile; Google needs it "
                "to renew the token.",
                file=stderr,
            )
    if not any(r.status == "done" for r in results):
        print("aidome-token: no tool was set up.", file=stderr)
        return 1
    return 1 if any(r.status == "failed" for r in results) else 0


def _print(token: str, expires_in: int, fmt: str, stdout: TextIO) -> int:
    seconds_left = max(0, int(expires_in))
    expires_on = int(time.time()) + seconds_left
    if fmt == "json":
        # Preserve the legacy schema for Azure CLI, cache-aware tools and timestamp readers.
        body = {
            "access_token": token,
            "token_type": "Bearer",
            "expires_on": expires_on,
            "expires_in": seconds_left,
            "expires_at": datetime.fromtimestamp(expires_on, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        json.dump(body, stdout)
        stdout.write("\n")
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
    stderr: TextIO,
    browser: loopback.Browser | None = None,
) -> dict[str, Any] | None:
    if store is None:
        path = default_cache_path(oidc.CACHE_FILE_NAME)
        store = oidc.TokenStore(build_persistence(path, stderr))
    return oidc.sign_in(
        target,
        client_id,
        opener=opener,
        store=store,
        stderr=stderr,
        client_secret=os.environ.get(oidc.CLIENT_SECRET_ENV) or None,
        logout=args.logout,
        sleep=sleep,
        browser=browser,
    )


if __name__ == "__main__":
    sys.exit(main())
