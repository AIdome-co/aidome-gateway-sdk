"""AIdome Gateway SDK. Importing the base package performs no network activity."""

from .client import AsyncGatewayClient, GatewayClient
from .config import GatewayConfig, MCPConfig, RetryPolicy
from .errors import (
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    GatewayError,
    GatewayTimeoutError,
    IndeterminateOutcomeError,
    MCPRemoteError,
    NotFoundError,
    PolicyDeniedError,
    ProtocolError,
    RateLimitError,
    ServerError,
    TransportError,
    UnexpectedRedirectError,
    UnsupportedCapabilityError,
    ValidationError,
)
from .inference import (
    anthropic_client,
    async_anthropic_client,
    async_openai_client,
    openai_client,
)
from .mcp import AsyncMCPAdminClient, AsyncMCPClient, MCPAdminClient, MCPClient, MCPTool
from .metadata import (
    GatewayMetadata,
    ReasoningMetadata,
    extract_gateway_metadata,
    extract_stream_metadata,
)
from .models import ModelInfo, ModelList

__version__ = "0.1.0.dev0"

__all__ = [
    "AsyncGatewayClient",
    "AsyncMCPAdminClient",
    "AsyncMCPClient",
    "AuthenticationError",
    "ConflictError",
    "ForbiddenError",
    "GatewayClient",
    "GatewayConfig",
    "GatewayError",
    "GatewayMetadata",
    "GatewayTimeoutError",
    "IndeterminateOutcomeError",
    "MCPAdminClient",
    "MCPClient",
    "MCPConfig",
    "MCPRemoteError",
    "MCPTool",
    "ModelInfo",
    "ModelList",
    "NotFoundError",
    "PolicyDeniedError",
    "ProtocolError",
    "RateLimitError",
    "ReasoningMetadata",
    "RetryPolicy",
    "ServerError",
    "TransportError",
    "UnexpectedRedirectError",
    "UnsupportedCapabilityError",
    "ValidationError",
    "extract_gateway_metadata",
    "extract_stream_metadata",
    "anthropic_client",
    "async_anthropic_client",
    "async_openai_client",
    "openai_client",
]
