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
from .mcp import (
    AsyncMCPAdminClient,
    AsyncMCPClient,
    MCPAdminClient,
    MCPClient,
    MCPTool,
    MCPToolAnnotations,
)
from .metadata import (
    GatewayMetadata,
    ReasoningMetadata,
    extract_gateway_metadata,
    extract_stream_metadata,
)
from .models import (
    ModelCatalog,
    ModelCatalogEntry,
    ModelInfo,
    ModelInfoDetails,
    ModelList,
    ModelPricing,
)
from .token_provider import aidome_token_provider

__version__ = "0.2.0.dev0"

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
    "MCPToolAnnotations",
    "ModelCatalog",
    "ModelCatalogEntry",
    "ModelInfo",
    "ModelInfoDetails",
    "ModelList",
    "ModelPricing",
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
    "aidome_token_provider",
    "anthropic_client",
    "async_anthropic_client",
    "async_openai_client",
    "openai_client",
]
