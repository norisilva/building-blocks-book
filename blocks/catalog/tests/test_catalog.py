"""Unit, HTTP, and MCP tests for catalog building block."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from pathlib import Path

from catalog.adapters.inbound.http_server import CatalogHttpServer
from catalog.adapters.inbound.mcp_server import CatalogMcpServer
from catalog.adapters.outbound.filesystem_repository import FilesystemCatalogRepository
from catalog.application.service import CatalogService
from catalog.config.loader import ConfigurationError, load_config, validate_config
from catalog.domain.search import DEFAULT_STOPWORDS, TermFrequencySearchStrategy, WeightedFieldsSearchStrategy

BLOCK_ROOT = Path(__file__).resolve().parents[1]
BLOCKS_DIR = BLOCK_ROOT.parent


class SilentLogger:
    def log(self, level: str, message: str, **fields) -> None:
        return


class TestCatalogSearchAndLocalization(unittest.TestCase):
    def setUp(self) -> None:
        repo = FilesystemCatalogRepository((BLOCKS_DIR,))
        strategy = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})
        self.service = CatalogService(repo, strategy, stopwords=DEFAULT_STOPWORDS)

    def test_search_matches_english_and_portuguese_terms(self) -> None:
        en_results = self.service.search("deduplication")
        self.assertTrue(any(item["name"] == "idempotency" for item in en_results))

        pt_results = self.service.search("duplicidade", locale="pt-BR")
        self.assertTrue(any(item["name"] == "idempotency" for item in pt_results))
        idem = next(item for item in pt_results if item["name"] == "idempotency")
        self.assertEqual(idem["title"], "Idempotência")

    def test_term_frequency_strategy_works(self) -> None:
        repo = FilesystemCatalogRepository((BLOCKS_DIR,))
        strategy = TermFrequencySearchStrategy(("name", "title", "purpose", "keywords"))
        svc = CatalogService(repo, strategy, stopwords=DEFAULT_STOPWORDS)
        results = svc.search("mcp discovery")
        self.assertEqual(results[0]["name"], "catalog")

    def test_config_examples_validate(self) -> None:
        for file_name in ("minimal.config.json", "custom.config.json"):
            cfg = load_config(BLOCK_ROOT / "examples" / file_name, {})
            self.assertIn(cfg.search.strategy, {"weighted_fields", "term_frequency"})
        with self.assertRaises(ConfigurationError):
            validate_config({"bad": True})


class TestCatalogHttpAndMcp(unittest.TestCase):
    def setUp(self) -> None:
        repo = FilesystemCatalogRepository((BLOCKS_DIR,))
        strategy = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})
        self.service = CatalogService(repo, strategy, stopwords=DEFAULT_STOPWORDS)
        self.server = CatalogHttpServer(("127.0.0.1", 0), self.service, SilentLogger())
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_http_endpoints(self) -> None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{self.base_url}/v1/blocks?query=duplicidade&locale=pt-BR", timeout=5) as resp:
            data = json.loads(resp.read())
            self.assertEqual(resp.status, 200)
            self.assertTrue(any(b["name"] == "idempotency" for b in data["blocks"]))

        with opener.open(f"{self.base_url}/v1/blocks/catalog/contracts/mcp", timeout=5) as resp:
            contract = json.loads(resp.read())
            self.assertEqual(resp.status, 200)
            self.assertEqual(len(contract["tools"]), 3)

    def test_mcp_stdio_flow(self) -> None:
        mcp = CatalogMcpServer(self.service)
        init = mcp.handle_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode())
        self.assertIn("serverInfo", init["result"])

        call = mcp.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "search_blocks", "arguments": {"query": "deduplication", "locale": "en"}},
                }
            ).encode()
        )
        self.assertFalse(call["result"]["isError"])
        names = [b["name"] for b in call["result"]["structuredContent"]["blocks"]]
        self.assertIn("idempotency", names)


if __name__ == "__main__":
    unittest.main()
