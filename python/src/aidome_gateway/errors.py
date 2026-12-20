"""Small, redacted error surface for direct SDK transport calls."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _safe_value(value: object) -> str | None:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    candidate = str(value)
    return candidate if _SAFE_VALUE.fullmatch(candidate) else None


class GatewayError(Exception):
    """Base error. Its text and repr never contain response bodies or credentials."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        request_id: str | None = None,
        retry_after: float | None = None,
        indeterminate: bool = False,
        rpc_code: int | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = _safe_value(code)
        self.request_id = _safe_value(request_id)
        self.retry_after = retry_after
        self.indeterminate = indeterminate
        self.rpc_code = rpc_code
        super().__init__(message)

    def __repr__(self) -> str:
        fields = []
        if self.status_code is not None:
            fields.append(f"status_code={self.status_code}")
        if self.code is not None:
            fields.append(f"code={self.code!r}")
        if self.request_id is not None:
            fields.append(f"request_id={self.request_id!r}")
        if self.rpc_code is not None:
            fields.append(f"rpc_code={self.rpc_code}")
        if self.indeterminate:
            fields.append("indeterminate=True")
        suffix = ", ".join(fields)
        return f"{type(self).__name__}({suffix})" if suffix else f"{type(self).__name__}()"


class AuthenticationError(GatewayError):
    """The supplied credential was absent or rejected."""


class ForbiddenError(GatewayError):
    """The current identity is not allowed to perform the operation."""


class PolicyDeniedError(ForbiddenError):
    """A source-confirmed policy denial; never an authorization substitute."""


class NotFoundError(GatewayError):
    """The requested Gateway resource was not found."""


class ConflictError(GatewayError):
    """The Gateway rejected the operation because of a conflict."""


class ValidationError(GatewayError):
    """Local input or Gateway request validation failed."""


class RateLimitError(GatewayError):
    """The Gateway rate limit was reached."""


class ServerError(GatewayError):
    """The Gateway returned a server error."""


class ProtocolError(GatewayError):
    """A Gateway response did not match the expected protocol shape."""


class UnsupportedCapabilityError(GatewayError):
    """The SDK deliberately does not expose this unqualified operation."""


class TransportError(GatewayError):
    """A request could not be completed safely."""


class GatewayTimeoutError(TransportError):
    """A Gateway request exceeded its configured timeout."""


class IndeterminateOutcomeError(TransportError):
    """A POST may have been dispatched, but no definitive response arrived."""

    def __init__(self, message: str, *, request_id: str | None = None) -> None:
        super().__init__(message, request_id=request_id, indeterminate=True)


class UnexpectedRedirectError(TransportError):
    """A redirect was returned and intentionally not followed."""


class MCPRemoteError(GatewayError):
    """The MCP endpoint returned a JSON-RPC error in an HTTP response."""


def _error_code(body: object) -> str | None:
    if not isinstance(body, Mapping):
        return None
    error = body.get("error")
    if not isinstance(error, Mapping):
        return None
    return _safe_value(error.get("code"))


def error_for_http_response(
    status_code: int,
    body: object,
    *,
    request_id: str | None,
    retry_after: float | None,
) -> GatewayError:
    """Map HTTP status and known machine codes without exposing server prose."""
    code = _error_code(body)
    common: dict[str, Any] = {
        "status_code": status_code,
        "code": code,
        "request_id": request_id,
        "retry_after": retry_after,
    }
    if code == "policy_blocked":
        return PolicyDeniedError("Gateway policy denied the request", **common)
    if status_code == 401:
        return AuthenticationError("Gateway authentication failed", **common)
    if status_code == 403:
        return ForbiddenError("Gateway authorization denied the request", **common)
    if status_code == 404:
        return NotFoundError("Gateway resource was not found", **common)
    if status_code == 409:
        return ConflictError("Gateway request conflicted with current state", **common)
    if status_code == 422:
        return ValidationError("Gateway rejected the request as invalid", **common)
    if status_code == 400:
        return ValidationError("Gateway rejected the request", **common)
    if status_code == 429:
        return RateLimitError("Gateway rate limit was reached", **common)
    if status_code >= 500:
        return ServerError("Gateway server error", **common)
    return GatewayError("Gateway returned an unsuccessful response", **common)
