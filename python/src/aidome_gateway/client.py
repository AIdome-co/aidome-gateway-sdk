"""Direct typed helpers for model metadata."""

from __future__ import annotations

from typing import Any

from .config import GatewayConfig
from .models import ModelInfo, ModelList, parse_model, parse_model_list, validate_model_id
from .transport import AsyncJSONTransport, JSONTransport, build_url


class GatewayClient:
    """Small metadata client; inference calls use the official native clients."""

    def __init__(self, config: GatewayConfig, *, transport: Any = None) -> None:
        self._config = config
        self._transport = JSONTransport(config, transport=transport)

    def list_models(self) -> ModelList:
        value = self._transport.request("GET", build_url(self._config.base_url, "models"))
        return parse_model_list(value)

    def get_model(self, model_id: str) -> ModelInfo:
        exact_id = validate_model_id(model_id)
        value = self._transport.request("GET", build_url(self._config.base_url, "models", exact_id))
        return parse_model(value)

    def close(self) -> None:
        self._transport.close()

    def __enter__(self) -> GatewayClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class AsyncGatewayClient:
    """Async small metadata client; inference calls use official native clients."""

    def __init__(self, config: GatewayConfig, *, transport: Any = None) -> None:
        self._config = config
        self._transport = AsyncJSONTransport(config, transport=transport)

    async def list_models(self) -> ModelList:
        value = await self._transport.request("GET", build_url(self._config.base_url, "models"))
        return parse_model_list(value)

    async def get_model(self, model_id: str) -> ModelInfo:
        exact_id = validate_model_id(model_id)
        value = await self._transport.request(
            "GET", build_url(self._config.base_url, "models", exact_id)
        )
        return parse_model(value)

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def __aenter__(self) -> AsyncGatewayClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
