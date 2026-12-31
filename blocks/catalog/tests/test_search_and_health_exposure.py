"""Shape filter, zero-score search, minLength boundary and what /health publishes about rejected files."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from catalog.adapters.inbound.http_server import CatalogHttpServer
from catalog.adapters.outbound.filesystem_repository import FilesystemCatalogRepository
from catalog.adapters.outbound.json_schema import schema_violations
from catalog.application.service import CatalogService
from catalog.domain.search import DEFAULT_STOPWORDS, TermFrequencySearchStrategy, WeightedFieldsSearchStrategy

BLOCK_ROOT = Path(__file__).resolve().parents[1]
OPENAPI = json.loads((BLOCK_ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
SHAPES = {
    "alpha": "network-service",
    "beta": "network-service",
    "gamma": "event-driven-capability",
}
UNUSED_SHAPE = "runtime-coupled-component"
NO_MATCH = "zzzunmatchedterm"


class SilentLogger:
    def log(self, level: str, message: str, **fields) -> None:
        return


def write_block(root: Path, name: str, **changes: Any) -> None:
    base = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
    contract = {"name": "api", "type": "openapi", "path": "contracts/openapi.json"}
    (root / name).mkdir(parents=True)
    text = json.dumps({**base, "name": name, "contracts": [contract], **changes}, ensure_ascii=False)
    (root / name / "block.json").write_text(text, encoding="utf-8")


class ServedRoots(unittest.TestCase):
    strategy: Any = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.root = self.scratch / "served"
        self.missing_root = self.scratch / "vanished"
        self.root.mkdir()
        self.populate()
        repository = FilesystemCatalogRepository((self.root, self.missing_root))
        self.service = CatalogService(repository, self.strategy, stopwords=DEFAULT_STOPWORDS)
        self.server = CatalogHttpServer(("127.0.0.1", 0), self.service, SilentLogger())
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def populate(self) -> None:
        for name, shape in SHAPES.items():
            write_block(self.root, name, shape=shape)

    def get(self, target: str) -> tuple[int, str]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", target)
        response = connection.getresponse()
        return response.status, response.read().decode("utf-8")

    def names(self, target: str) -> list[str]:
        status, text = self.get(target)
        self.assertEqual(status, 200, text)
        return sorted(item["name"] for item in json.loads(text)["blocks"])


class TestShapeFilter(ServedRoots):
    def test_shape_returns_exactly_the_blocks_of_that_shape(self) -> None:
        for shape in sorted(set(SHAPES.values())):
            expected = sorted(name for name, declared in SHAPES.items() if declared == shape)
            with self.subTest(shape=shape):
                self.assertEqual(self.names(f"/v1/blocks?shape={shape}"), expected)

    def test_shape_that_no_block_has_returns_none(self) -> None:
        self.assertEqual(self.names(f"/v1/blocks?shape={UNUSED_SHAPE}"), [])

    def test_every_returned_summary_carries_the_requested_shape(self) -> None:
        _, text = self.get("/v1/blocks?shape=event-driven-capability")
        self.assertEqual([item["shape"] for item in json.loads(text)["blocks"]], ["event-driven-capability"])

    def test_no_shape_returns_every_block(self) -> None:
        self.assertEqual(self.names("/v1/blocks"), sorted(SHAPES))


class TestZeroScoreIsNotReturned(ServedRoots):
    def test_terms_that_match_nothing_return_no_block_over_http(self) -> None:
        self.assertEqual(self.names(f"/v1/blocks?query={NO_MATCH}"), [])

    def test_terms_that_match_nothing_return_no_block_for_both_strategies(self) -> None:
        strategies = (self.strategy, TermFrequencySearchStrategy(("name", "title", "purpose", "keywords")))
        for strategy in strategies:
            repository = FilesystemCatalogRepository((self.root,))
            service = CatalogService(repository, strategy, stopwords=DEFAULT_STOPWORDS)
            with self.subTest(strategy=type(strategy).__name__):
                self.assertEqual(service.search(NO_MATCH), [])
                self.assertEqual([item["name"] for item in service.search("gamma")], ["gamma"])

    def test_only_the_matching_block_is_returned(self) -> None:
        self.assertEqual(self.names("/v1/blocks?query=alpha"), ["alpha"])


class TestMinLengthBoundary(unittest.TestCase):
    def test_text_at_the_exact_minimum_is_accepted(self) -> None:
        for minimum, text in ((1, "a"), (2, "ab"), (3, "abc")):
            with self.subTest(minimum=minimum):
                self.assertEqual(schema_violations(text, {"minLength": minimum}), [])

    def test_text_one_character_short_is_refused(self) -> None:
        for minimum, text in ((1, ""), (2, "a"), (3, "ab")):
            with self.subTest(minimum=minimum):
                self.assertEqual(len(schema_violations(text, {"minLength": minimum})), 1)

    def test_one_character_title_loads(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            write_block(Path(scratch), "short", title="T")
            snapshot = FilesystemCatalogRepository((Path(scratch),)).load_snapshot()
        self.assertEqual((sorted(snapshot.entries), snapshot.rejected), (["short"], []))


class TestHealthHidesServerPaths(ServedRoots):
    def populate(self) -> None:
        write_block(self.root, "good")
        write_block(self.root, "bad", title=7)
        (self.root / "broken").mkdir()
        (self.root / "broken" / "block.json").write_text("{not json", encoding="utf-8")

    def health(self) -> tuple[str, dict[str, Any]]:
        status, text = self.get("/health")
        self.assertEqual(status, 200, text)
        return text, json.loads(text)

    def test_rejected_files_are_relative_to_their_root(self) -> None:
        _, body = self.health()
        self.assertEqual(body["status"], "degraded")
        files = sorted(item["file"] for item in body["rejected"])
        self.assertEqual(files, ["bad/block.json", "broken/block.json", "vanished"])

    def test_no_absolute_path_reaches_the_response(self) -> None:
        text, body = self.health()
        for item in body["rejected"]:
            with self.subTest(file=item["file"]):
                self.assertFalse(Path(item["file"]).is_absolute())
                self.assertNotIn("\\", item["file"])
                self.assertNotIn(":", item["file"])
        for secret in (str(self.scratch), self.scratch.as_posix(), self.scratch.name, json.dumps(str(self.scratch))[1:-1]):
            self.assertNotIn(secret, text)

    def test_openapi_says_the_file_is_relative(self) -> None:
        declared = OPENAPI["components"]["schemas"]["Health"]["properties"]["rejected"]["items"]["properties"]["file"]
        self.assertIn("relative", declared["description"])

    def test_the_absolute_path_stays_available_for_the_log(self) -> None:
        snapshot = FilesystemCatalogRepository((self.root, self.missing_root)).load_snapshot()
        located = {item.file: Path(item.file_path) for item in snapshot.rejected}
        self.assertEqual(located["bad/block.json"], self.root / "bad" / "block.json")
        self.assertEqual(located["vanished"], self.missing_root)


if __name__ == "__main__":
    unittest.main()
