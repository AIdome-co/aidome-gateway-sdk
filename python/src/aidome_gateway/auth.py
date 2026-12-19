"""Credential helpers. Tokens are never included in reprs, logs, or errors."""

from __future__ import annotations

from collections.abc import Callable

from .errors import AuthenticationError


def resolve_token(provider: Callable[[], str]) -> str:
    try:
        token = provider()
    except Exception:
        raise AuthenticationError("Credential provider failed") from None
    if not isinstance(token, str) or not token.strip() or token != token.strip():
        raise AuthenticationError("Credential provider returned no token")
    if any(ord(char) < 32 or ord(char) == 127 for char in token):
        raise AuthenticationError("Credential provider returned an invalid token")
    return token
