"""JSON-RPC 2.0 and MCP protocol behaviour of the stdio adapter, driven through the real server."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from catalog.adapters.inbound.mcp_server import CatalogMcpServer
from catalog.adapters.outbound.filesystem_repository import FilesystemCatalogRepository
from catalog.application.service import CatalogService
from catalog.domain.search import DEFAULT_STOPWORDS, WeightedFieldsSearchStrategy

BLOCK_ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((BLOCK_ROOT / "contracts" / "mcp.json").read_text(encoding="utf-8"))
META = "io.modelcontextprotocol/"
ROOTS: dict[str, Path] = {}


def setUpModule() -> None:
    """Serve a private copy of this block only, so sibling blocks under edit cannot affect the suite."""
    scratch = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(scratch.cleanup)
    copy = Path(scratch.name) / "blocks" / "catalog"
    copy.mkdir(parents=True)
    shutil.copy(BLOCK_ROOT / "block.json", copy / "block.json")
    shutil.copytree(BLOCK_ROOT / "contracts", copy / "contracts")
    ROOTS["blocks"] = copy.parent


def build_server() -> CatalogMcpServer:
    repository = FilesystemCatalogRepository((ROOTS["blocks"],))
    strategy = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})
    return CatalogMcpServer(CatalogService(repository, strategy, stopwords=DEFAULT_STOPWORDS))


def send(server: CatalogMcpServer, message: Any) -> dict[str, Any] | None:
    return server.handle_line(json.dumps(message).encode("utf-8"))


def request(method: str, params: Any = None, request_id: Any = 1) -> dict[str, Any]:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def call_tool(server: CatalogMcpServer, name: str, arguments: Any) -> dict[str, Any]:
    send(server, request("initialize", {}))
    return send(server, request("tools/call", {"name": name, "arguments": arguments}, 2))["result"]


class TestJsonRpcEnvelope(unittest.TestCase):
    def setUp(self) -> None:
        self.server = build_server()

    def test_parse_error_carries_null_id(self) -> None:
        for raw in (b"{not json\n", b"\xff\xfe\n", b'{"a": NaN}\n'):
            reply = self.server.handle_line(raw)
            self.assertEqual(reply["error"]["code"], -32700, raw)
            self.assertIn("id", reply)
            self.assertIsNone(reply["id"])

    def test_blank_lines_are_ignored(self) -> None:
        for raw in (b"\n", b"\r\n", b"   \n", b""):
            self.assertIsNone(self.server.handle_line(raw), raw)

    def test_invalid_request_carries_null_id_when_none_is_usable(self) -> None:
        for message in ([], [request("ping")], 5, "text", {"jsonrpc": "2.0"}, {"jsonrpc": "2.0", "method": 5}):
            reply = send(self.server, message)
            self.assertEqual(reply["error"]["code"], -32600, message)
            self.assertIsNone(reply["id"], message)
        reply = send(self.server, {"jsonrpc": "2.0", "id": 9})
        self.assertEqual((reply["error"]["code"], reply["id"]), (-32600, 9))

    def test_jsonrpc_version_is_required(self) -> None:
        for version in (None, "1.0", 2.0, "2"):
            message = {"id": 7, "method": "tools/list"}
            if version is not None:
                message["jsonrpc"] = version
            reply = send(self.server, message)
            self.assertEqual(reply["error"]["code"], -32600, version)
            self.assertEqual(reply["id"], 7)

    def test_invalid_id_type_is_an_invalid_request_with_null_id(self) -> None:
        for bad_id in (True, None, [1], {"a": 1}, 1.5):
            reply = send(self.server, request("initialize", {}, bad_id))
            self.assertEqual(reply["error"]["code"], -32600, bad_id)
            self.assertIsNone(reply["id"], bad_id)

    def test_responses_from_the_client_are_ignored(self) -> None:
        self.assertIsNone(send(self.server, {"jsonrpc": "2.0", "id": 1, "result": {}}))
        self.assertIsNone(send(self.server, {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "x"}}))

    def test_notifications_get_no_reply_even_when_invalid(self) -> None:
        self.assertIsNone(send(self.server, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(send(self.server, {"jsonrpc": "2.0", "method": "no/such", "params": []}))

    def test_notification_does_not_change_server_state(self) -> None:
        send(self.server, {"jsonrpc": "2.0", "method": "initialize", "params": {}})
        reply = send(self.server, request("ping"))
        self.assertEqual(reply["error"]["code"], -32601)

    def test_string_ids_are_echoed(self) -> None:
        reply = send(self.server, request("initialize", {}, "abc"))
        self.assertEqual(reply["id"], "abc")

    def test_serve_writes_one_ascii_line_per_reply_and_skips_blank_input(self) -> None:
        lines = [b"\n", json.dumps(request("initialize", {})).encode(), b"\n", b"\n", b"{oops\n"]
        out = io.BytesIO()
        self.server.serve(io.BytesIO(b"".join(lines)), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([reply.get("id") for reply in replies], [1, None])
        out.getvalue().decode("ascii")


class TestProtocolVersion(unittest.TestCase):
    def setUp(self) -> None:
        self.server = build_server()

    def initialize(self, version: Any) -> dict[str, Any]:
        return send(self.server, request("initialize", {"protocolVersion": version}))

    def test_initialize_honours_each_supported_version(self) -> None:
        for version in CONTRACT["supported_versions"]:
            self.assertEqual(self.initialize(version)["result"]["protocolVersion"], version)

    def test_initialize_falls_back_to_the_handshake_revision(self) -> None:
        for version in ("1999-01-01", 5, None, ["2025-03-26"]):
            answered = self.initialize(version)["result"]["protocolVersion"]
            self.assertEqual(answered, CONTRACT["legacy_revision"], version)

    def test_initialize_without_params_answers_the_handshake_revision(self) -> None:
        reply = send(self.server, request("initialize"))
        self.assertEqual(reply["result"]["protocolVersion"], CONTRACT["legacy_revision"])

    def test_stateless_call_rejects_unsupported_version(self) -> None:
        meta = {META + "protocolVersion": "1999-01-01", META + "clientCapabilities": {}}
        reply = send(self.server, request("tools/list", {"_meta": meta}))
        self.assertEqual(reply["error"]["code"], CONTRACT["extensions"]["unsupported_version_error_code"])
        self.assertEqual(reply["error"]["data"]["supported"], CONTRACT["supported_versions"])

    def test_stateless_call_without_meta_is_invalid_params(self) -> None:
        reply = send(self.server, request("tools/list", {}))
        self.assertEqual(reply["error"]["code"], -32602)


class TestTools(unittest.TestCase):
    def setUp(self) -> None:
        self.server = build_server()

    def test_every_tool_input_schema_is_closed(self) -> None:
        send(self.server, request("initialize", {}))
        tools = send(self.server, request("tools/list", {}, 2))["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["search_blocks", "describe_block", "get_contract"])
        for tool in tools:
            self.assertIs(tool["inputSchema"].get("additionalProperties"), False, tool["name"])

    def test_get_contract_accepts_and_ignores_locale(self) -> None:
        self.assertIn("locale", CONTRACT["tools"][2]["inputSchema"]["properties"])
        plain = call_tool(self.server, "get_contract", {"name": "catalog", "contract": "mcp"})
        localized = call_tool(self.server, "get_contract", {"name": "catalog", "contract": "mcp", "locale": "pt-BR"})
        self.assertFalse(localized["isError"])
        self.assertEqual(localized["structuredContent"], plain["structuredContent"])

    def test_unknown_argument_is_a_tool_error(self) -> None:
        result = call_tool(self.server, "describe_block", {"name": "catalog", "extra": "x"})
        self.assertTrue(result["isError"])

    def test_unsupported_locale_is_a_tool_error_not_a_crash(self) -> None:
        for tool, arguments in (
            ("search_blocks", {"query": "catalog", "locale": "fr"}),
            ("describe_block", {"name": "catalog", "locale": ""}),
            ("get_contract", {"name": "catalog", "contract": "mcp", "locale": "fr"}),
        ):
            result = call_tool(build_server(), tool, arguments)
            self.assertTrue(result["isError"], tool)
            self.assertIn("locale", result["content"][0]["text"])

    def test_service_locale_error_is_mapped_to_a_tool_error(self) -> None:
        for tool in self.server._tools:
            tool["inputSchema"]["properties"]["locale"].pop("enum", None)
        result = call_tool(self.server, "search_blocks", {"query": "catalog", "locale": "fr"})
        self.assertTrue(result["isError"])
        self.assertIn("locale", result["content"][0]["text"])

    def test_non_ascii_tool_output_is_written_as_ascii_json_line(self) -> None:
        result = call_tool(self.server, "describe_block", {"name": "catalog", "locale": "pt-BR"})
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])

    def test_unknown_tool_and_bad_params(self) -> None:
        send(self.server, request("initialize", {}))
        self.assertEqual(send(self.server, request("tools/call", {"name": "nope"}))["error"]["code"], -32602)
        self.assertEqual(send(self.server, request("tools/call", []))["error"]["code"], -32602)
        self.assertEqual(send(self.server, request("no/such", {}))["error"]["code"], -32601)


class TestContractDocumentsTheRealSurface(unittest.TestCase):
    def test_versions_and_extensions_are_declared(self) -> None:
        self.assertEqual(CONTRACT["supported_versions"], [CONTRACT["revision"], CONTRACT["legacy_revision"]])
        extensions = CONTRACT["extensions"]
        self.assertEqual(extensions["unsupported_version_error_code"], -32022)
        for key in ("methods", "result_fields", "meta_keys"):
            self.assertTrue(extensions[key], key)

    def test_observed_extension_surface_is_declared(self) -> None:
        server = build_server()
        extensions = CONTRACT["extensions"]
        meta = {META + "protocolVersion": CONTRACT["revision"], META + "clientCapabilities": {}}
        declared_fields = set(extensions["result_fields"])
        for method in extensions["methods"]:
            result = send(server, request(method, {"_meta": meta}))["result"]
            standard = {"tools", "capabilities", "instructions", "_meta"}
            self.assertLessEqual(set(result) - standard, declared_fields, method)
            self.assertLessEqual(set(result["_meta"]), set(extensions["meta_keys"]))
        listing = send(server, request("tools/list", {"_meta": meta}))["result"]
        self.assertLessEqual(set(listing) - {"tools", "_meta"}, declared_fields)


if __name__ == "__main__":
    unittest.main()
