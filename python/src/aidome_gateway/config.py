"""Immutable endpoint, credential, and retry configuration."""

from __future__ import annotations

import ipaddress
import math
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit, urlunsplit

from .errors import ValidationError

TokenProvider = Callable[[], str]


def _is_loopback(host: str) -> bool:
    lowered = host.lower().strip("[]")
    if lowered == "localhost":
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def _validate_url(
    value: str,
    *,
    allow_insecure_loopback: bool,
    verify_tls: bool | ssl.SSLContext,
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("A Gateway base URL is required")
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise ValidationError("Gateway base URL is invalid") from None
    if parsed.scheme not in {"https", "http"} or not hostname:
        raise ValidationError("Gateway base URL must be an absolute HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("Gateway base URL must not include credentials")
    if parsed.query or parsed.fragment:
        raise ValidationError("Gateway base URL must not include a query or fragment")
    if parsed.scheme == "http" and not (allow_insecure_loopback and _is_loopback(hostname)):
        raise ValidationError("HTTP is permitted only for explicitly enabled loopback fixtures")
    if verify_tls is False and not (allow_insecure_loopback and _is_loopback(hostname)):
        raise ValidationError("TLS verification can be disabled only for loopback fixtures")

    decoded_path = unquote(parsed.path)
    if any(segment in {".", ".."} for segment in decoded_path.split("/")):
        raise ValidationError("Gateway base URL path must not contain traversal segments")
    normalized_path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, normalized_path, "", ""))


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Opt-in bounded retries for idempotent GET requests only."""

    max_attempts: int = 1
    base_delay_seconds: float = 0.2
    max_delay_seconds: float = 2.0

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_attempts, bool)
            or not isinstance(self.max_attempts, int)
            or not 1 <= self.max_attempts <= 5
        ):
            raise ValidationError("Retry attempts must be between 1 and 5")
        if (
            isinstance(self.base_delay_seconds, bool)
            or isinstance(self.max_delay_seconds, bool)
            or not isinstance(self.base_delay_seconds, (int, float))
            or not isinstance(self.max_delay_seconds, (int, float))
            or not math.isfinite(self.base_delay_seconds)
            or not math.isfinite(self.max_delay_seconds)
            or self.base_delay_seconds < 0
            or self.max_delay_seconds < 0
        ):
            raise ValidationError("Retry delays must be zero or greater")
        if self.base_delay_seconds > self.max_delay_seconds:
            raise ValidationError("Base retry delay cannot exceed the maximum delay")


@dataclass(frozen=True, slots=True)
class _TransportConfig:
    base_url: str
    token_provider: TokenProvider = field(repr=False, compare=False)
    timeout_seconds: float = 30.0
    max_response_bytes: int = 16 * 1024 * 1024
    max_concurrency: int = 32
    allow_insecure_loopback: bool = False
    verify_tls: bool | ssl.SSLContext = field(default=True, repr=False, compare=False)
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)

    def _validate_common(self, *, inference: bool) -> None:
        if not callable(self.token_provider):
            raise ValidationError("A token provider callback is required")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValidationError("Timeout must be greater than zero")
        if (
            isinstance(self.max_response_bytes, bool)
            or not isinstance(self.max_response_bytes, int)
            or self.max_response_bytes <= 0
        ):
            raise ValidationError("Maximum response size must be greater than zero")
        if (
            isinstance(self.max_concurrency, bool)
            or not isinstance(self.max_concurrency, int)
            or not 1 <= self.max_concurrency <= 256
        ):
            raise ValidationError("Maximum concurrency must be between 1 and 256")
        if not isinstance(self.allow_insecure_loopback, bool):
            raise ValidationError("Loopback HTTP option must be a boolean")
        if not isinstance(self.verify_tls, (bool, ssl.SSLContext)):
            raise ValidationError("TLS verification must be a boolean or SSLContext")
        if not isinstance(self.retry_policy, RetryPolicy):
            raise ValidationError("retry_policy must be a RetryPolicy")
        normalized = _validate_url(
            self.base_url,
            allow_insecure_loopback=self.allow_insecure_loopback,
            verify_tls=self.verify_tls,
        )
        if inference:
            path = urlsplit(normalized).path
            if path.endswith("/v1/v1"):
                raise ValidationError("Inference base URL must contain exactly one /v1 suffix")
            if not path.endswith("/v1"):
                raise ValidationError("Inference base URL must end in /v1")
        object.__setattr__(self, "base_url", normalized)


@dataclass(frozen=True, slots=True)
class GatewayConfig(_TransportConfig):
    """Explicit AI Gateway endpoint and inference credential configuration."""

    def __post_init__(self) -> None:
        self._validate_common(inference=True)


@dataclass(frozen=True, slots=True)
class MCPConfig(_TransportConfig):
    """Explicit backend/MCP endpoint and runtime or admin credential configuration."""

    def __post_init__(self) -> None:
        self._validate_common(inference=False)
