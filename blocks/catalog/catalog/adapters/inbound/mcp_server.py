"""Inbound MCP stdio JSON-RPC 2.0 adapter exposing English discovery tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from catalog import BLOCK_NAME, VERSION
from catalog.application.service import CatalogService
from catalog.domain.errors import (
    BlockNotFoundError,
    ContractUnavailableError,
    InvalidLocaleError,
    InvalidShapeError,
)

JSONRPC_VERSION = "2.0"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
UNSUPPORTED_VERSION = -32022
META_PREFIX = "io.modelcontextprotocol/"
CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"


class ProtocolError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.payload = {"code": code, "message": message}
        if data is not None:
            self.payload["data"] = data


class ToolError(Exception):
    """Execution error surfaced back to the calling AI agent."""


class CatalogMcpServer:
    def __init__(self, service: CatalogService, cache_ttl_ms: int = 300_000, cache_scope: str = "public") -> None:
        contract = json.loads((CONTRACTS_DIR / "mcp.json").read_text(encoding="utf-8-sig"))
        self._service = service
        self._instructions = contract["instructions"]
        self._capabilities = contract["capabilities"]
        self._tools = contract["tools"]
        self._legacy_revision = contract["legacy_revision"]
        self._supported_versions = contract["supported_versions"]
        self._identity = {"name": BLOCK_NAME, "version": VERSION}
        self._cache = {"ttlMs": cache_ttl_ms, "cacheScope": cache_scope}
        self._initialized = False
        self._methods = {
            "server/discover": self._discover,
            "tools/list": self._list_tools,
            "tools/call": self._call_tool,
        }

    def serve(self, stdin_bin, stdout_bin) -> None:
        for line in stdin_bin:
            response = self.handle_line(line)
            if response is not None:
                stdout_bin.write(json.dumps(response).encode("ascii") + b"\n")
                stdout_bin.flush()

    def handle_line(self, raw_line: bytes) -> dict[str, Any] | None:
        if not raw_line.strip():
            return None
        try:
            msg = json.loads(raw_line.decode("utf-8"), parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return _jsonrpc_error(ProtocolError(PARSE_ERROR, "Line is not valid UTF-8 JSON"))
        if _is_client_response(msg):
            return None
        try:
            _check_envelope(msg)
        except ProtocolError as err:
            return _jsonrpc_error(err, _usable_id(msg))
        if "id" not in msg:
            return None
        try:
            result = self._dispatch(msg["method"], msg.get("params", {}))
        except ProtocolError as err:
            return _jsonrpc_error(err, msg["id"])
        return {"jsonrpc": JSONRPC_VERSION, "id": msg["id"], "result": result}

    def _dispatch(self, method: str, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise ProtocolError(INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            return self._initialize(params)
        if method == "ping" and self._initialized:
            return {}
        if method not in self._methods:
            raise ProtocolError(METHOD_NOT_FOUND, "Unknown method")
        if self._initialized and "_meta" not in params:
            return self._methods[method](params)
        self._check_meta(params.get("_meta"))
        return {
            **self._methods[method](params),
            "resultType": "complete",
            "_meta": {META_PREFIX + "serverInfo": self._identity},
        }

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        self._initialized = True
        requested = params.get("protocolVersion")
        supported = isinstance(requested, str) and requested in self._supported_versions
        return {
            "protocolVersion": requested if supported else self._legacy_revision,
            "capabilities": self._capabilities,
            "serverInfo": self._identity,
            "instructions": self._instructions,
        }

    def _check_meta(self, meta: Any) -> None:
        for key in ("protocolVersion", "clientCapabilities"):
            if not isinstance(meta, dict) or META_PREFIX + key not in meta:
                raise ProtocolError(INVALID_PARAMS, f"Missing {META_PREFIX}{key} in params._meta")
        requested = meta[META_PREFIX + "protocolVersion"]
        if requested not in self._supported_versions:
            raise ProtocolError(
                UNSUPPORTED_VERSION,
                "Unsupported protocol version",
                {"supported": self._supported_versions, "requested": requested},
            )

    def _discover(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "supportedVersions": self._supported_versions,
            "capabilities": self._capabilities,
            "instructions": self._instructions,
            **self._cache,
        }

    def _list_tools(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"tools": self._tools, **self._cache}

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        tool = next((item for item in self._tools if item["name"] == name), None)
        if tool is None:
            raise ProtocolError(INVALID_PARAMS, "Unknown tool")
        arguments = params.get("arguments", {})
        try:
            _validate_args(arguments, tool["inputSchema"])
            content = self._execute(name, arguments)
        except ToolError as err:
            return {"content": [{"type": "text", "text": str(err)}], "isError": True}
        return {
            "content": [{"type": "text", "text": json.dumps(content, ensure_ascii=False)}],
            "structuredContent": content,
            "isError": False,
        }

    def _execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if tool_name == "search_blocks":
                return {
                    "blocks": self._service.search(
                        query=args.get("query", ""),
                        shape=args.get("shape"),
                        locale=args.get("locale"),
                    )
                }
            if tool_name == "describe_block":
                return self._service.describe(args["name"], locale=args.get("locale"))
            if tool_name == "get_contract":
                return self._service.get_contract(args["name"], args["contract"])
        except (InvalidShapeError, InvalidLocaleError) as err:
            raise ToolError(str(err)) from None
        except BlockNotFoundError:
            raise ToolError("Block not found. Call search_blocks to list available blocks.") from None
        except ContractUnavailableError as err:
            declared = ", ".join(err.declared_contracts)
            raise ToolError(f"Contract unavailable. Declared contracts {declared}.") from None
        raise ProtocolError(INVALID_PARAMS, "Unknown tool")


def _validate_args(args: Any, schema: dict[str, Any]) -> None:
    if not isinstance(args, dict):
        raise ToolError("arguments must be a JSON object")
    props = schema["properties"]
    for key in args:
        if key not in props:
            raise ToolError(f"Unknown argument {key}")
    for key in schema.get("required", []):
        if key not in args:
            raise ToolError(f"Missing required argument {key}")
    for key, val in args.items():
        if not isinstance(val, str):
            raise ToolError(f"Argument {key} must be string")
        allowed = props[key].get("enum")
        if allowed and val not in allowed:
            raise ToolError(f"Invalid value for {key}")


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _is_client_response(msg: Any) -> bool:
    return isinstance(msg, dict) and "method" not in msg and ("result" in msg or "error" in msg)


def _is_valid_id(value: Any) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool)


def _usable_id(msg: Any) -> str | int | None:
    candidate = msg.get("id") if isinstance(msg, dict) else None
    return candidate if _is_valid_id(candidate) else None


def _check_envelope(msg: Any) -> None:
    if not isinstance(msg, dict):
        raise ProtocolError(INVALID_REQUEST, "A request must be one JSON object; batches are not supported")
    if msg.get("jsonrpc") != JSONRPC_VERSION:
        raise ProtocolError(INVALID_REQUEST, 'jsonrpc must be "2.0"')
    if not isinstance(msg.get("method"), str):
        raise ProtocolError(INVALID_REQUEST, "method must be a string")
    if "id" in msg and not _is_valid_id(msg["id"]):
        raise ProtocolError(INVALID_REQUEST, "id must be a string or an integer")


def _jsonrpc_error(err: ProtocolError, request_id: str | int | None = None) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": err.payload}
