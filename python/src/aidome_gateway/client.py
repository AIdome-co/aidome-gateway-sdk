"""Direct typed helpers for model metadata."""

from __future__ import annotations

import math
from collections.abc import AsyncIterator, Iterator
from typing import Any

from .config import GatewayConfig
from .errors import ProtocolError, ValidationError
from .models import (
    ModelCatalog,
    ModelInfo,
    ModelList,
    parse_model,
    parse_model_info,
    parse_model_list,
    validate_model_id,
)
from .transport import AsyncJSONTransport, JSONTransport, build_url


def _rerank(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProtocolError("Gateway rerank response was not an object", code="invalid_rerank")
    results = value.get("results", value.get("data"))
    if not isinstance(results, list):
        raise ProtocolError("Gateway rerank response omitted results", code="invalid_rerank")
    for item in results:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("index"), int)
            or isinstance(item.get("index"), bool)
            or item.get("index", -1) < 0
        ):
            raise ProtocolError(
                "Gateway rerank response contained an invalid result", code="invalid_rerank"
            )
        score = item.get("relevance_score", item.get("score"))
        if (
            not isinstance(score, (int, float))
            or isinstance(score, bool)
            or not math.isfinite(score)
        ):
            raise ProtocolError(
                "Gateway rerank response contained an invalid score", code="invalid_rerank"
            )
        if "document" in item and not isinstance(item["document"], (str, dict)):
            raise ProtocolError(
                "Gateway rerank response contained an invalid document", code="invalid_rerank"
            )
    return value


class GatewayClient:
    """Typed metadata/non-chat client; chat uses the official native clients."""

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

    def model_info(self) -> ModelCatalog:
        value = self._transport.request("GET", build_url(self._config.base_url, "model", "info"))
        return parse_model_info(value)

    def rerank(
        self,
        model: str,
        query: str,
        documents: list[str | dict[str, Any]],
        *,
        top_n: int | None = None,
        top_k: int | None = None,
        return_documents: bool | None = None,
    ) -> dict[str, Any]:
        if not model or not query or not documents:
            raise ValidationError("Rerank requires model, query, and at least one document")
        if any(
            not isinstance(item, str)
            and not (isinstance(item, dict) and isinstance(item.get("text"), str))
            for item in documents
        ):
            raise ValidationError("Each rerank document must be text or an object with text")
        if top_n is not None and (
            not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1
        ):
            raise ValidationError("Rerank top_n must be a positive integer")
        if top_k is not None and (
            not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1
        ):
            raise ValidationError("Rerank top_k must be a positive integer")
        body: dict[str, Any] = {"model": model, "query": query, "documents": documents}
        if top_n is not None:
            body["top_n"] = top_n
        if top_k is not None:
            body["top_k"] = top_k
        if return_documents is not None:
            body["return_documents"] = return_documents
        return _rerank(
            self._transport.request("POST", build_url(self._config.base_url, "rerank"), body=body)
        )

    def fim_completion(
        self, model: str, prompt: str, *, suffix: str | None = None, **parameters: Any
    ) -> dict[str, Any]:
        allowed = {
            "max_tokens",
            "min_tokens",
            "temperature",
            "top_p",
            "stop",
            "random_seed",
            "seed",
        }
        if not model or not isinstance(prompt, str):
            raise ValidationError("FIM requires model and prompt")
        if set(parameters) - allowed:
            raise ValidationError("Unsupported FIM parameter")
        body = {"model": model, "prompt": prompt, **parameters}
        if suffix is not None:
            body["suffix"] = suffix
        value = self._transport.request(
            "POST", build_url(self._config.base_url, "fim", "completions"), body=body
        )
        if not isinstance(value, dict) or not isinstance(value.get("choices"), list):
            raise ProtocolError("Gateway FIM response had an unexpected shape", code="invalid_fim")
        return value

    def stream_fim_completion(
        self, model: str, prompt: str, *, suffix: str | None = None, **parameters: Any
    ) -> Iterator[Any]:
        allowed = {
            "max_tokens",
            "min_tokens",
            "temperature",
            "top_p",
            "stop",
            "random_seed",
            "seed",
        }
        if not model or not isinstance(prompt, str) or set(parameters) - allowed:
            raise ValidationError("Invalid FIM request")
        body = {"model": model, "prompt": prompt, "stream": True, **parameters}
        if suffix is not None:
            body["suffix"] = suffix
        return self._transport.stream_json(
            build_url(self._config.base_url, "fim", "completions"), body
        )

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

    async def model_info(self) -> ModelCatalog:
        value = await self._transport.request(
            "GET", build_url(self._config.base_url, "model", "info")
        )
        return parse_model_info(value)

    async def rerank(
        self,
        model: str,
        query: str,
        documents: list[str | dict[str, Any]],
        *,
        top_n: int | None = None,
        top_k: int | None = None,
        return_documents: bool | None = None,
    ) -> dict[str, Any]:
        if not model or not query or not documents:
            raise ValidationError("Rerank requires model, query, and at least one document")
        if any(
            not isinstance(item, str)
            and not (isinstance(item, dict) and isinstance(item.get("text"), str))
            for item in documents
        ):
            raise ValidationError("Each rerank document must be text or an object with text")
        if top_n is not None and (
            not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1
        ):
            raise ValidationError("Rerank top_n must be a positive integer")
        if top_k is not None and (
            not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1
        ):
            raise ValidationError("Rerank top_k must be a positive integer")
        body: dict[str, Any] = {"model": model, "query": query, "documents": documents}
        if top_n is not None:
            body["top_n"] = top_n
        if top_k is not None:
            body["top_k"] = top_k
        if return_documents is not None:
            body["return_documents"] = return_documents
        return _rerank(
            await self._transport.request(
                "POST", build_url(self._config.base_url, "rerank"), body=body
            )
        )

    async def fim_completion(
        self, model: str, prompt: str, *, suffix: str | None = None, **parameters: Any
    ) -> dict[str, Any]:
        allowed = {
            "max_tokens",
            "min_tokens",
            "temperature",
            "top_p",
            "stop",
            "random_seed",
            "seed",
        }
        if not model or not isinstance(prompt, str) or set(parameters) - allowed:
            raise ValidationError("Invalid FIM request")
        body = {"model": model, "prompt": prompt, **parameters}
        if suffix is not None:
            body["suffix"] = suffix
        value = await self._transport.request(
            "POST", build_url(self._config.base_url, "fim", "completions"), body=body
        )
        if not isinstance(value, dict) or not isinstance(value.get("choices"), list):
            raise ProtocolError("Gateway FIM response had an unexpected shape", code="invalid_fim")
        return value

    async def stream_fim_completion(
        self, model: str, prompt: str, *, suffix: str | None = None, **parameters: Any
    ) -> AsyncIterator[Any]:
        allowed = {
            "max_tokens",
            "min_tokens",
            "temperature",
            "top_p",
            "stop",
            "random_seed",
            "seed",
        }
        if not model or not isinstance(prompt, str) or set(parameters) - allowed:
            raise ValueError("Invalid FIM request")
        body = {"model": model, "prompt": prompt, "stream": True, **parameters}
        if suffix is not None:
            body["suffix"] = suffix
        return self._transport.stream_json(
            build_url(self._config.base_url, "fim", "completions"), body
        )

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def __aenter__(self) -> AsyncGatewayClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
