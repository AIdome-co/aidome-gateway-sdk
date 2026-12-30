"""Sign-in at Google Workspace, Okta or Keycloak.

Okta and Keycloak sign in in the browser (authorization code with PKCE, see
``loopback``) when one can be opened, else with a device code (RFC 8628).
Google signs in with a device code only: its TVs and Limited Input client
cannot take a browser redirect.

Microsoft Entra ID goes through MSAL in ``cli``; every other identity provider
the gateway trusts goes through this module, which speaks plain OAuth 2.0 with
the standard library.

The endpoints come from the issuer's own ``/.well-known/openid-configuration``,
whose ``issuer`` must equal the configured one (OpenID Connect Discovery 1.0,
section 4.3), so a discovery document cannot send the user to another host.
"""

from __future__ import annotations

import base64
import binascii
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, TextIO
from urllib.parse import urlencode, urlparse

from aidome_token import loopback

CACHE_FILE_NAME = "oidc_token_cache.bin"
# The name of the variable holding Google's client secret, not a secret itself.
CLIENT_SECRET_ENV = "AIDOME_TOKEN_CLIENT_SECRET"  # nosec B105  # pragma: allowlist secret
GOOGLE_ISSUER = "https://accounts.google.com"
PROVIDERS = frozenset({"google", "okta", "keycloak", "oidc"})
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

# What each provider signs in with when the server names no scopes. Google
# accepts only these three on a device; Okta returns a refresh token only for
# offline_access; Keycloak returns one by default.
DEFAULT_SCOPES = {
    "google": ["openid", "email", "profile"],
    "okta": ["openid", "profile", "offline_access"],
    "keycloak": ["openid"],
    "oidc": ["openid"],
}
# Renew this many seconds before a cached token expires.
EXPIRY_MARGIN = 60


class OIDCError(Exception):
    """A failure to report on stderr; never carries a token."""


SIGN_IN_ENDED = "You have to sign in again. Run aidome-token in a terminal."


def check_issuer(provider: str, issuer: str) -> str:
    """The issuer, refusing one that cannot belong to ``provider``."""
    issuer = (issuer or "").strip().rstrip("/")
    parsed = urlparse(issuer)
    path = parsed.path or ""
    reason = ""
    if provider not in PROVIDERS:
        reason = f"names an unknown provider {provider!r}"
    elif parsed.scheme != "https" or not parsed.hostname:
        reason = "is not an https URL"
    elif provider == "google" and issuer != GOOGLE_ISSUER:
        reason = f"is not {GOOGLE_ISSUER}"
    elif provider == "okta" and not path.startswith("/oauth2/"):
        # The org authorization server's access tokens are for Okta's own APIs
        # and cannot be validated by anyone else.
        reason = "is an Okta org authorization server; use a custom one (/oauth2/<id>)"
    elif provider == "keycloak" and "/realms/" not in path:
        reason = "is not a Keycloak realm (/realms/<name>)"
    if reason:
        raise OIDCError(f"The sign-in issuer {issuer!r} {reason}; refusing to sign in.")
    return issuer


def token_kind(issuer: str) -> str:
    """Google user access tokens are opaque, so Google sends its ID token."""
    return "id_token" if issuer == GOOGLE_ISSUER else "access_token"


def _read_json(opener: Callable[..., Any], request: urllib.request.Request) -> dict[str, Any]:
    try:
        with opener(request, timeout=15) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # OAuth errors arrive as 400 with a JSON body (RFC 6749, section 5.2).
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            raise OIDCError(f"{request.full_url} answered HTTP {exc.code}.") from None
    except (urllib.error.URLError, OSError) as exc:
        raise OIDCError(
            f"Could not reach {request.full_url}: {getattr(exc, 'reason', exc)}."
        ) from None
    except ValueError:
        raise OIDCError(f"{request.full_url} did not answer with JSON.") from None
    if not isinstance(body, dict):
        raise OIDCError(f"{request.full_url} did not answer with a JSON object.")
    return body


def _post(opener: Callable[..., Any], url: str, form: dict[str, str]) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=urlencode(form).encode("ascii"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    return _read_json(opener, request)


def discover(issuer: str, opener: Callable[..., Any]) -> dict[str, str]:
    """The token endpoint the issuer publishes, and its device and browser
    sign-in endpoints where it offers them."""
    request = urllib.request.Request(
        issuer + "/.well-known/openid-configuration", headers={"Accept": "application/json"}
    )
    meta = _read_json(opener, request)
    if str(meta.get("issuer") or "").rstrip("/") != issuer:
        raise OIDCError(
            f"{issuer} publishes configuration for another issuer; refusing to sign in."
        )
    endpoints = {}
    for key in ("token_endpoint", "device_authorization_endpoint", "authorization_endpoint"):
        url = str(meta.get(key) or "")
        if urlparse(url).scheme == "https":
            endpoints[key] = url
    if "token_endpoint" not in endpoints:
        raise OIDCError(f"{issuer} publishes no https token_endpoint; refusing to sign in.")
    return endpoints


def _error(body: dict[str, Any]) -> str:
    return str(body.get("error_description") or body.get("error") or "unknown error")


def _expires_at(body: dict[str, Any], token: str, now: float) -> float:
    """The token's own ``exp`` when it is a JWT, else ``expires_in`` from now."""
    parts = token.split(".")
    if len(parts) == 3:
        try:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            exp = json.loads(base64.urlsafe_b64decode(padded)).get("exp")
            if isinstance(exp, int | float):
                return float(exp)
        except (ValueError, binascii.Error, AttributeError):
            pass
    return now + float(body.get("expires_in") or 0)


class TokenStore:
    """Tokens per issuer and client, in an encrypted persistence.

    ``persistence`` is anything with ``load() -> str`` and ``save(str)``, as
    msal_extensions builds it.
    """

    def __init__(self, persistence: Any) -> None:
        self._persistence = persistence

    def _all(self) -> dict[str, Any]:
        try:
            data = json.loads(self._persistence.load() or "{}")
        except (ValueError, OSError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, key: str) -> dict[str, Any]:
        entry = self._all().get(key)
        return entry if isinstance(entry, dict) else {}

    def put(self, key: str, entry: dict[str, Any] | None) -> None:
        data = self._all()
        if entry:
            data[key] = entry
        else:
            data.pop(key, None)
        self._persistence.save(json.dumps(data))


def _device_flow(
    endpoints: dict[str, str],
    client_id: str,
    scopes: list[str],
    client_secret: str | None,
    opener: Callable[..., Any],
    stderr: TextIO,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> dict[str, Any]:
    if "device_authorization_endpoint" not in endpoints:
        raise OIDCError(
            "The identity provider offers no device-code sign-in. Ask your AIdome admin "
            "to enable the device authorization grant for the client."
        )
    started = clock()
    code = _post(
        opener,
        endpoints["device_authorization_endpoint"],
        {"client_id": client_id, "scope": " ".join(scopes)},
    )
    if "device_code" not in code or "user_code" not in code:
        raise OIDCError(f"Could not start a device-code sign-in: {_error(code)}")
    # Google names it verification_url; RFC 8628 names it verification_uri.
    where = code.get("verification_uri") or code.get("verification_url") or ""
    print(
        f"To sign in, open {where} and enter the code {code['user_code']}.", file=stderr, flush=True
    )
    deadline = started + float(code.get("expires_in") or 600)
    interval = float(code.get("interval") or 5)
    form = {
        "grant_type": DEVICE_GRANT,
        "device_code": str(code["device_code"]),
        "client_id": client_id,
    }
    if client_secret:
        form["client_secret"] = client_secret
    while clock() < deadline:
        sleep(interval)
        body = _post(opener, endpoints["token_endpoint"], form)
        error = body.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5  # RFC 8628, section 3.5
            continue
        if error:
            raise OIDCError(f"Sign-in failed. {_error(body)}")
        return body
    raise OIDCError("Sign-in failed. The device code expired before you signed in.")


def _browser_flow(
    endpoints: dict[str, str],
    issuer: str,
    client_id: str,
    scopes: list[str],
    client_secret: str | None,
    opener: Callable[..., Any],
    stderr: TextIO,
    browser: loopback.Browser,
    port: int | None = None,
) -> dict[str, Any]:
    try:
        code, redirect_uri, verifier = loopback.wait_for_code(
            endpoints["authorization_endpoint"],
            {"client_id": client_id, "scope": " ".join(scopes)},
            issuer=issuer,
            browser=browser,
            stderr=stderr,
            port=loopback.REDIRECT_PORT if port is None else port,
        )
    except loopback.PortInUse:
        raise
    except loopback.BrowserSignInError as exc:
        raise OIDCError(str(exc)) from None
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    body = _post(opener, endpoints["token_endpoint"], form)
    if body.get("error"):
        raise OIDCError(f"Sign-in failed. {_error(body)}")
    return body


def sign_in(
    target: dict[str, Any],
    client_id: str,
    *,
    opener: Callable[..., Any],
    store: TokenStore,
    stderr: TextIO,
    client_secret: str | None = None,
    logout: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] | None = None,
    browser: loopback.Browser | None = None,
    prompt: bool = True,
) -> dict[str, Any] | None:
    """``{"token", "expires_on"}`` for the gateway, or None after a logout.

    With a ``browser``, a new sign-in happens there; without one, or when the
    provider or the redirect port rules it out, with a device code. Without
    ``prompt`` it fails instead.
    """
    clock = clock or time.time
    provider = str(target.get("provider") or "")
    issuer = check_issuer(provider, str(target.get("issuer") or ""))
    key = f"{issuer}|{client_id}"
    if logout:
        store.put(key, None)
        return None

    kind = token_kind(issuer)
    if provider == "google" and not client_secret:
        raise OIDCError(
            "Google sign-in needs the client secret of the TVs and Limited Input "
            f"devices client. Set {CLIENT_SECRET_ENV} to the value your AIdome admin gives you."
        )
    scopes = [s for s in target.get("scopes") or [] if isinstance(s, str) and s]
    scopes = scopes or DEFAULT_SCOPES[provider]

    now = clock()
    cached = store.get(key)
    if cached.get("token") and float(cached.get("expires_on") or 0) - EXPIRY_MARGIN > now:
        return {"token": cached["token"], "expires_on": int(cached["expires_on"])}

    endpoints = discover(issuer, opener)
    body: dict[str, Any] = {}
    if cached.get("refresh_token"):
        form = {
            "grant_type": "refresh_token",
            "refresh_token": str(cached["refresh_token"]),
            "client_id": client_id,
        }
        if client_secret:
            form["client_secret"] = client_secret
        body = _post(opener, endpoints["token_endpoint"], form)
        if body.get("error") or not body.get(kind):
            body = {}  # the session ended, or the refresh carries no token of this kind
    if not body and not prompt:
        raise OIDCError(SIGN_IN_ENDED)
    if not body and browser and provider != "google" and "authorization_endpoint" in endpoints:
        try:
            # A server-registered client names its callback port; others use ours.
            port = target.get("redirect_port")
            body = _browser_flow(
                endpoints,
                issuer,
                client_id,
                scopes,
                client_secret,
                opener,
                stderr,
                browser,
                port if isinstance(port, int) else None,
            )
        except loopback.PortInUse as exc:
            print(f"{exc} Signing in with a device code instead.", file=stderr, flush=True)
    if not body:
        body = _device_flow(
            endpoints, client_id, scopes, client_secret, opener, stderr, sleep, clock
        )
    token = body.get(kind)
    if not isinstance(token, str) or not token:
        raise OIDCError(f"Sign-in failed. {issuer} returned no {kind}.")

    expires_on = _expires_at(body, token, clock())
    store.put(
        key,
        {
            "token": token,
            "expires_on": expires_on,
            # Providers may rotate it, or omit it on refresh to keep the old one.
            "refresh_token": body.get("refresh_token") or cached.get("refresh_token"),
        },
    )
    return {"token": token, "expires_on": int(expires_on)}
