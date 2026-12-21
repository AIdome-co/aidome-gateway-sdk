"""A token provider that signs in with the ``aidome-token`` helper and caches the token.

``aidome_token_provider()`` returns a callable for ``GatewayConfig(token_provider=...)``.
The first call runs ``aidome-token --format json``, which signs in through the
organization's identity provider (a browser, or a device code where none opens) and
prints the token with its lifetime. Later calls return the cached token until it is
``refresh_margin`` seconds from expiry, then run the helper again; the helper refreshes
silently from its own cache, so the browser opens only when the sign-in has lapsed.

Token values never appear in errors, reprs or logs.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable, Sequence

from .errors import AuthenticationError

__all__ = ["aidome_token_provider"]

DEFAULT_COMMAND = "aidome-token"


def _now() -> float:
    return time.monotonic()


def aidome_token_provider(
    server: str | None = None,
    *,
    command: str | Sequence[str] = DEFAULT_COMMAND,
    extra_args: Sequence[str] = (),
    refresh_margin: float = 60.0,
    timeout: float = 300.0,
) -> Callable[[], str]:
    """Return a cached token provider backed by the ``aidome-token`` helper.

    ``server`` is the AIdome server URL; leave it out to use ``AIDOME_SERVER``, which
    the helper reads itself. ``extra_args`` are passed through, for example
    ``("--device-code",)`` or ``("--issuer", issuer)``. ``timeout`` bounds one run of
    the helper, sign-in included.
    """
    if server is not None and (not isinstance(server, str) or not server.strip()):
        raise ValueError("server must be a non-empty URL or None")
    if refresh_margin < 0:
        raise ValueError("refresh_margin must not be negative")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    base = [command] if isinstance(command, str) else list(command)
    if not base or not all(isinstance(part, str) and part for part in base):
        raise ValueError("command must name the aidome-token executable")
    argv = [*base, "--format", "json"]
    if server is not None:
        argv.append(f"--server={server}")
    argv.extend(extra_args)

    lock = threading.Lock()
    cached: dict[str, object] = {}

    def run() -> tuple[str, float]:
        try:
            completed = subprocess.run(
                argv,
                stdout=subprocess.PIPE,
                stderr=None,
                check=False,
                timeout=timeout,
            )
        except FileNotFoundError:
            raise AuthenticationError(
                "aidome-token was not found; install it or pass command="
            ) from None
        except subprocess.TimeoutExpired:
            raise AuthenticationError("aidome-token did not finish signing in in time") from None
        except OSError:
            raise AuthenticationError("aidome-token could not be started") from None
        if completed.returncode != 0:
            raise AuthenticationError(
                f"aidome-token failed with exit code {completed.returncode}; see its output above"
            )
        try:
            payload = json.loads(completed.stdout)
        except (ValueError, UnicodeDecodeError):
            raise AuthenticationError("aidome-token printed output that is not JSON") from None
        if not isinstance(payload, dict):
            raise AuthenticationError("aidome-token printed output that is not a token")
        token = payload.get("access_token")
        expires_in = payload.get("expires_in")
        if not isinstance(token, str) or not token:
            raise AuthenticationError("aidome-token printed no access token")
        if isinstance(expires_in, bool) or not isinstance(expires_in, (int, float)):
            raise AuthenticationError("aidome-token printed no token lifetime")
        return token, _now() + max(0.0, float(expires_in))

    def provider() -> str:
        with lock:
            token = cached.get("token")
            expires_at = cached.get("expires_at")
            if (
                isinstance(token, str)
                and isinstance(expires_at, float)
                and _now() < expires_at - refresh_margin
            ):
                return token
            cached.clear()
            token, expires_at = run()
            cached["token"] = token
            cached["expires_at"] = expires_at
            return token

    return provider
