"""Allowlisted MCP API wrapper over Core's authorized JSON-RPC proxy."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from typing import Any, cast

from .config import MCPConfig
from .errors import (
    MCPRemoteError,
    PolicyDeniedError,
    ProtocolError,
    UnsupportedCapabilityError,
    ValidationError,
)
from .transport import AsyncJSONTransport, JSONTransport, build_url

_SLUG = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_TOOL_NAME = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-")
_ALLOWED_METHODS = {"tools/list", "tools/call", "resources/list", "resources/read"}


def _validate_slug(slug: str) -> str:
    if (
        not isinstance(slug, str)
        or not slug
        or len(slug) > 128
        or any(char not in _SLUG for char in slug)
    ):
        raise ValidationError("MCP server slug is invalid")
    return slug


def _validate_tool_name(name: str) -> str:
    if (
        not isinstance(name, str)
        or not name
        or len(name) > 256
        or any(char not in _TOOL_NAME for char in name)
    ):
        raise ValidationError("MCP tool name is invalid")
    return name


def _rpc_error(body: object, request_id: str) -> Any:
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or body.get("id") != request_id:
        raise ProtocolError(
            "MCP response did not match the request",
            code="invalid_jsonrpc_response",
            request_id=request_id,
        )
    has_result = "result" in body
    has_error = "error" in body
    if has_result == has_error:
        raise ProtocolError(
            "MCP response must contain exactly one result or error",
            code="invalid_jsonrpc_response",
            request_id=request_id,
        )
    if has_error:
        error = body.get("error")
        if (
            not isinstance(error, dict)
            or not isinstance(error.get("code"), int)
            or isinstance(error.get("code"), bool)
            or not isinstance(error.get("message"), str)
        ):
            raise ProtocolError(
                "MCP returned a malformed JSON-RPC error",
                code="invalid_jsonrpc_error",
                request_id=request_id,
            )
        code = error["code"]
        message = error["message"].lower()
        if code == -32000 and ("policy denied" in message or "blocked by policy" in message):
            raise PolicyDeniedError(
                "MCP operation was denied by Gateway policy",
                status_code=200,
                request_id=request_id,
                rpc_code=code,
            )
        raise MCPRemoteError(
            "MCP endpoint returned a JSON-RPC error",
            status_code=200,
            request_id=request_id,
            rpc_code=code,
        )
    return body["result"]


@dataclass(frozen=True, slots=True)
class MCPToolAnnotations:
    """Untrusted MCP display hints. Never use these values for authorization."""

    read_only_hint: bool | None = None
    destructive_hint: bool | None = None
    idempotent_hint: bool | None = None
    open_world_hint: bool | None = None


@dataclass(frozen=True, slots=True)
class MCPTool:
    name: str
    server_slug: str
    description: str
    input_schema: dict[str, Any]
    extra: dict[str, Any]
    title: str | None = None
    output_schema: dict[str, Any] | None = None
    annotations: MCPToolAnnotations | None = None


class _Tools:
    def __init__(self, client: MCPClient | AsyncMCPClient) -> None:
        self._client = client

    def list(self, server_slug: str) -> list[MCPTool]:
        if isinstance(self._client, AsyncMCPClient):
            raise TypeError("Use await client.tools.alist(...) with AsyncMCPClient")
        result = self._client.rpc("tools/list", {}, server=server_slug)
        return _parse_tools(result, server_slug)

    def call(self, server_slug: str, name: str, arguments: dict[str, Any] | None = None) -> Any:
        if isinstance(self._client, AsyncMCPClient):
            raise TypeError("Use await client.tools.acall(...) with AsyncMCPClient")
        return self._client.rpc(
            "tools/call",
            {"name": name, "arguments": {} if arguments is None else arguments},
            server=server_slug,
        )

    async def alist(self, server_slug: str) -> builtins.list[MCPTool]:
        result = await self._client.rpc("tools/list", {}, server=server_slug)
        return _parse_tools(result, server_slug)

    async def acall(
        self, server_slug: str, name: str, arguments: dict[str, Any] | None = None
    ) -> Any:
        return await self._client.rpc(
            "tools/call",
            {"name": name, "arguments": {} if arguments is None else arguments},
            server=server_slug,
        )


class _Resources:
    def __init__(self, client: MCPClient | AsyncMCPClient) -> None:
        self._client = client

    def list(self, server_slug: str | None = None) -> list[dict[str, Any]]:
        if isinstance(self._client, AsyncMCPClient):
            raise TypeError("Use await client.resources.alist(...) with AsyncMCPClient")
        result = self._client.rpc("resources/list", {}, server=server_slug)
        return _parse_resource_list(result)

    def read(self, server_slug: str, uri: str) -> Any:
        if isinstance(self._client, AsyncMCPClient):
            raise TypeError("Use await client.resources.aread(...) with AsyncMCPClient")
        return self._client.rpc("resources/read", {"uri": uri}, server=server_slug)

    async def alist(self, server_slug: str | None = None) -> builtins.list[dict[str, Any]]:
        result = await self._client.rpc("resources/list", {}, server=server_slug)
        return _parse_resource_list(result)

    async def aread(self, server_slug: str, uri: str) -> Any:
        return await self._client.rpc("resources/read", {"uri": uri}, server=server_slug)


def _parse_tools(result: Any, slug: str) -> list[MCPTool]:
    if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
        raise ProtocolError(
            "MCP tools/list result had an unexpected shape", code="invalid_tools_list"
        )
    tools: list[MCPTool] = []
    prefix = f"{slug}__"
    for item in result["tools"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ProtocolError("MCP tools/list returned an invalid tool", code="invalid_tool")
        name = item["name"]
        if name.startswith(prefix):
            name = name[len(prefix) :]
        schema = item.get("inputSchema", item.get("input_schema", {}))
        if not isinstance(schema, dict):
            raise ProtocolError("MCP tool input schema was not an object", code="invalid_tool")
        description = item.get("description", "")
        if not isinstance(description, str):
            description = ""
        title = item.get("title")
        if title is not None and not isinstance(title, str):
            raise ProtocolError("MCP tool title was invalid", code="invalid_tool")
        output_schema = item.get("outputSchema", item.get("output_schema"))
        if output_schema is not None and not isinstance(output_schema, dict):
            raise ProtocolError("MCP tool output schema was invalid", code="invalid_tool")
        raw_annotations = item.get("annotations")
        annotations = None
        if raw_annotations is not None:
            if not isinstance(raw_annotations, dict):
                raise ProtocolError("MCP tool annotations were invalid", code="invalid_tool")
            hints: dict[str, bool | None] = {}
            for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                hint = raw_annotations.get(key)
                if hint is not None and not isinstance(hint, bool):
                    raise ProtocolError("MCP tool annotation hint was invalid", code="invalid_tool")
                hints[key] = hint
            annotations = MCPToolAnnotations(
                read_only_hint=hints["readOnlyHint"],
                destructive_hint=hints["destructiveHint"],
                idempotent_hint=hints["idempotentHint"],
                open_world_hint=hints["openWorldHint"],
            )
        extra = {
            key: value
            for key, value in item.items()
            if key
            not in {
                "name",
                "title",
                "description",
                "inputSchema",
                "input_schema",
                "outputSchema",
                "output_schema",
                "annotations",
                "_origin",
            }
        }
        tools.append(
            MCPTool(
                name=name,
                server_slug=slug,
                description=description,
                input_schema=schema,
                extra=extra,
                title=title,
                output_schema=output_schema,
                annotations=annotations,
            )
        )
    return tools


def _parse_resource_list(result: Any) -> list[dict[str, Any]]:
    if not isinstance(result, dict) or not isinstance(result.get("resources"), list):
        raise ProtocolError(
            "MCP resources/list result had an unexpected shape", code="invalid_resources_list"
        )
    if not all(
        isinstance(item, dict) and isinstance(item.get("uri"), str) for item in result["resources"]
    ):
        raise ProtocolError(
            "MCP resources/list returned an invalid resource", code="invalid_resource"
        )
    return cast(list[dict[str, Any]], result["resources"])


class _UnavailableAdmin:
    def list_servers(self) -> list[dict[str, Any]]:
        raise UnsupportedCapabilityError(
            "Configure a separate administrator MCP client for server listing"
        )

    async def alist_servers(self) -> list[dict[str, Any]]:
        raise UnsupportedCapabilityError(
            "Configure a separate administrator MCP client for server listing"
        )


class MCPAdminClient:
    """Read-only MCP admin client. Construct with an administrator-only config."""

    def __init__(self, config: MCPConfig, *, transport: Any = None) -> None:
        self._transport = JSONTransport(config, transport=transport)
        self._config = config

    def list_servers(self) -> list[dict[str, Any]]:
        result = self._transport.request(
            "GET", build_url(self._config.base_url, "api", "gateway", "mcp", "admin", "servers", "")
        )
        if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
            raise ProtocolError(
                "MCP admin server list had an unexpected shape", code="invalid_admin_server_list"
            )
        return cast(list[dict[str, Any]], result)

    def close(self) -> None:
        self._transport.close()

    def __enter__(self) -> MCPAdminClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class AsyncMCPAdminClient:
    def __init__(self, config: MCPConfig, *, transport: Any = None) -> None:
        self._transport = AsyncJSONTransport(config, transport=transport)
        self._config = config

    async def list_servers(self) -> list[dict[str, Any]]:
        result = await self._transport.request(
            "GET", build_url(self._config.base_url, "api", "gateway", "mcp", "admin", "servers", "")
        )
        if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
            raise ProtocolError(
                "MCP admin server list had an unexpected shape", code="invalid_admin_server_list"
            )
        return result

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def __aenter__(self) -> AsyncMCPAdminClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class MCPClient:
    """Sync runtime MCP methods over the Core proxy. No upstream URL is accepted."""

    def __init__(
        self,
        config: MCPConfig,
        *,
        admin_config: MCPConfig | None = None,
        transport: Any = None,
        admin_transport: Any = None,
    ) -> None:
        self._config = config
        self._transport = JSONTransport(config, transport=transport)
        self.tools = _Tools(self)
        self.resources = _Resources(self)
        self.admin = (
            MCPAdminClient(admin_config, transport=admin_transport)
            if admin_config
            else _UnavailableAdmin()
        )

    def rpc(
        self, method: str, params: dict[str, Any] | None = None, *, server: str | None = None
    ) -> Any:
        if method not in _ALLOWED_METHODS:
            raise UnsupportedCapabilityError("MCP method is not enabled by this SDK")
        params = dict(params or {})
        if method in {"tools/list", "tools/call", "resources/read"} and not server:
            raise ValidationError("This MCP operation requires a configured server slug")
        if method == "resources/list" and server:
            server = _validate_slug(server)
        if server:
            server = _validate_slug(server)
        if method == "tools/call":
            raw_name = params.get("name")
            if not isinstance(raw_name, str):
                raise ValidationError("MCP tool name is invalid")
            tool_name = _validate_tool_name(raw_name)
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise ValidationError("MCP tool arguments must be an object")
            params = {"name": f"{server}__{tool_name}", "arguments": arguments}
        elif method == "resources/read":
            uri = params.get("uri")
            if (
                not isinstance(uri, str)
                or not uri
                or len(uri) > 4096
                or any(ord(ch) < 32 for ch in uri)
            ):
                raise ValidationError("MCP resource URI is invalid")
            params = {"uri": uri, "_server_slug": server}
        elif params:
            raise ValidationError("MCP list operations do not accept custom parameters")

        request_id = str(uuid.uuid4())
        path_segments = ["api", "gateway", "mcp", "proxy"]
        if server:
            path_segments.append(server)
        path_segments.append("")
        url = build_url(self._config.base_url, *path_segments)
        body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        response = self._transport.request("POST", url, body=body, request_id=request_id)
        return _rpc_error(response, request_id)

    def close(self) -> None:
        self._transport.close()
        if isinstance(self.admin, MCPAdminClient):
            self.admin.close()

    def __enter__(self) -> MCPClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class AsyncMCPClient:
    """Async equivalent of :class:`MCPClient`."""

    def __init__(
        self,
        config: MCPConfig,
        *,
        admin_config: MCPConfig | None = None,
        transport: Any = None,
        admin_transport: Any = None,
    ) -> None:
        self._config = config
        self._transport = AsyncJSONTransport(config, transport=transport)
        self.tools = _Tools(self)
        self.resources = _Resources(self)
        self.admin = (
            AsyncMCPAdminClient(admin_config, transport=admin_transport)
            if admin_config
            else _UnavailableAdmin()
        )

    async def rpc(
        self, method: str, params: dict[str, Any] | None = None, *, server: str | None = None
    ) -> Any:
        if method not in _ALLOWED_METHODS:
            raise UnsupportedCapabilityError("MCP method is not enabled by this SDK")
        params = dict(params or {})
        if method in {"tools/list", "tools/call", "resources/read"} and not server:
            raise ValidationError("This MCP operation requires a configured server slug")
        if method == "resources/list" and server:
            server = _validate_slug(server)
        if server:
            server = _validate_slug(server)
        if method == "tools/call":
            raw_name = params.get("name")
            if not isinstance(raw_name, str):
                raise ValidationError("MCP tool name is invalid")
            tool_name = _validate_tool_name(raw_name)
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise ValidationError("MCP tool arguments must be an object")
            params = {"name": f"{server}__{tool_name}", "arguments": arguments}
        elif method == "resources/read":
            uri = params.get("uri")
            if (
                not isinstance(uri, str)
                or not uri
                or len(uri) > 4096
                or any(ord(ch) < 32 for ch in uri)
            ):
                raise ValidationError("MCP resource URI is invalid")
            params = {"uri": uri, "_server_slug": server}
        elif params:
            raise ValidationError("MCP list operations do not accept custom parameters")

        request_id = str(uuid.uuid4())
        path_segments = ["api", "gateway", "mcp", "proxy"]
        if server:
            path_segments.append(server)
        path_segments.append("")
        url = build_url(self._config.base_url, *path_segments)
        body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        response = await self._transport.request("POST", url, body=body, request_id=request_id)
        return _rpc_error(response, request_id)

    async def aclose(self) -> None:
        await self._transport.aclose()
        if isinstance(self.admin, AsyncMCPAdminClient):
            await self.admin.aclose()

    async def __aenter__(self) -> AsyncMCPClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
