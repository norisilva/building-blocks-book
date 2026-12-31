"""Edge cases of descriptor loading: one bad descriptor, contract or root never takes the others down."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest import mock

from catalog.__main__ import INVALID_CONFIG_EXIT, main
from catalog.adapters.outbound.filesystem_repository import FilesystemCatalogRepository
from catalog.adapters.outbound.json_schema import SUPPORTED_KEYWORDS, schema_violations
from catalog.application.service import CatalogService
from catalog.domain.errors import ContractUnavailableError
from catalog.domain.models import CatalogSnapshot
from catalog.domain.search import DEFAULT_STOPWORDS, WeightedFieldsSearchStrategy
from tests.schema_validator import violations

BLOCK_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((BLOCK_ROOT / "contracts" / "block.schema.json").read_text(encoding="utf-8"))
NUMBERS_OUTSIDE_JSON = ("NaN", "Infinity", "-Infinity")
API_CONTRACT = {"name": "api", "type": "openapi", "path": "contracts/openapi.json"}
PT_BR = {"title": "Bloco", "purpose": "Finalidade", "keywords": ["bloco"]}
ANNOTATION_KEYWORDS = {"$schema", "title", "description"}
# Field named in the rejection reason -> descriptor changes that break block.schema.json.
SCHEMA_VIOLATIONS: dict[str, list[dict[str, Any]]] = {
    "title": [{"title": 7}, {"title": None}, {"title": ""}, {"title": ["Catalog"]}],
    "purpose": [{"purpose": None}, {"purpose": {"en": "x"}}],
    "version": [{"version": 1.0}, {"version": "1.0"}, {"version": "1.0.0\n"}],
    "keywords": [{"keywords": 5}, {"keywords": ["a", 5, None]}, {"keywords": "queue"}, {"keywords": []}],
    "when_to_use": [{"when_to_use": {"text": "x"}}, {"when_to_use": ["x"]}],
    "when_not_to_use": [{"when_not_to_use": 0}],
    "surprise": [{"surprise": 1}],
    "schema": [{"schema": "block/1"}],
    "owner_team": [{"owner_team": "platform"}, {"owner_team": {"name": "platform"}}],
    "uses": [{"uses": "catalog"}, {"uses": [5]}],
    "run_command": [{"run_command": ["python", "-m", "bad"]}],
    "health_endpoint": [{"health_endpoint": "health"}],
    "failure_modes": [{"failure_modes": []}],
    "portability": [{"portability": {"local_mode_depends_on_provider": "no", "exception": None}}],
    "infrastructure": [{"infrastructure": {"terraform": 5}}],
    "optional_dependencies": [{"optional_dependencies": ["boto3", "not a module"]}],
    "i18n": [{"i18n": [PT_BR]}, {"i18n": {}}, {"i18n": {"pt-BR": None}}, {"i18n": {"pt-BR": PT_BR, "fr": PT_BR}}],
    "i18n.pt-BR.title": [{"i18n": {"pt-BR": {**PT_BR, "title": 5}}}],
    "i18n.pt-BR.purpose": [{"i18n": {"pt-BR": {**PT_BR, "purpose": None}}}],
    "i18n.pt-BR.keywords": [{"i18n": {"pt-BR": {**PT_BR, "keywords": "bloco"}}}],
    "i18n.pt-BR.when_to_use": [{"i18n": {"pt-BR": {**PT_BR, "when_to_use": 5}}}],
}


def descriptor(name: str, **changes: Any) -> dict[str, Any]:
    base = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
    return {**base, "name": name, "contracts": [API_CONTRACT], **changes}


def write_block(root: Path, name: str, encoding: str = "utf-8", **changes: Any) -> Path:
    block_dir = root / name
    (block_dir / "contracts").mkdir(parents=True, exist_ok=True)
    text = json.dumps(descriptor(name, **changes), ensure_ascii=False)
    (block_dir / "block.json").write_text(text, encoding=encoding)
    return block_dir


def refuse_to_start():
    """Make a start of either server fail the test at once, where the old code would block forever."""
    started = AssertionError("the catalog started with a nonexistent root")
    return mock.patch.multiple("catalog.__main__", build_http_server=mock.Mock(side_effect=started),
                               build_mcp_server=mock.Mock(side_effect=started))


class WithRoots(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.roots = (Path(scratch.name) / "first", Path(scratch.name) / "second")
        for root in self.roots:
            root.mkdir()

    def load(self) -> CatalogSnapshot:
        return FilesystemCatalogRepository(self.roots).load_snapshot()

    def service(self) -> CatalogService:
        strategy = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})
        return CatalogService(FilesystemCatalogRepository(self.roots), strategy, stopwords=DEFAULT_STOPWORDS)

    def assert_only_bad_is_rejected(self, reason_part: str) -> CatalogSnapshot:
        write_block(self.roots[1], "good")
        snapshot = self.load()
        self.assertEqual(len(snapshot.rejected), 1, snapshot.rejected)
        self.assertIn(reason_part, snapshot.rejected[0].reason)
        self.assertIn("good", snapshot.entries)
        self.assertNotIn("bad", snapshot.entries)
        return snapshot


class TestDescriptorRejection(WithRoots):
    def test_contract_outside_the_block_directory(self) -> None:
        write_block(self.roots[0], "bad", contracts=[{**API_CONTRACT, "path": "../secret.json"}])
        self.assert_only_bad_is_rejected("escapes")

    def test_text_that_is_not_json(self) -> None:
        (self.roots[0] / "bad").mkdir()
        (self.roots[0] / "bad" / "block.json").write_text("{", encoding="utf-8")
        self.assert_only_bad_is_rejected("JSON")

    def test_invalid_values(self) -> None:
        cases = {
            "shape": {"shape": "other"},
            "status": {"status": "other"},
            "contract type": {"contracts": [{**API_CONTRACT, "type": "other"}]},
            "duplicate contract": {"contracts": [API_CONTRACT, API_CONTRACT]},
            "contract item": {"contracts": ["api"]},
            "contracts": {"contracts": []},
            "contract name": {"contracts": [{**API_CONTRACT, "name": ["api"]}]},
            "contract path": {"contracts": [{**API_CONTRACT, "path": 5}]},
            "contract type ": {"contracts": [{**API_CONTRACT, "type": ["openapi"]}]},
            "shape ": {"shape": ["network-service"]},
            "directory name": {"name": "different"},
        }
        for reason_part, changes in cases.items():
            with self.subTest(reason_part):
                text = json.dumps({**descriptor("bad"), **changes})
                (self.roots[0] / "bad").mkdir(exist_ok=True)
                (self.roots[0] / "bad" / "block.json").write_text(text, encoding="utf-8")
                self.assert_only_bad_is_rejected(reason_part.strip())

    def test_descriptor_that_breaks_the_schema_is_rejected_alone(self) -> None:
        for field, variants in SCHEMA_VIOLATIONS.items():
            for changes in variants:
                with self.subTest(field=field, changes=changes):
                    write_block(self.roots[0], "bad", **changes)
                    snapshot = self.assert_only_bad_is_rejected(field)
                    self.assertIn("block.schema.json", snapshot.rejected[0].reason)

    def test_reason_stays_short_when_many_fields_are_wrong(self) -> None:
        write_block(self.roots[0], "bad", **{f"extra{index}": index for index in range(50)})
        reason = self.assert_only_bad_is_rejected("extra0").rejected[0].reason
        self.assertLess(len(reason), 400)
        self.assertIn("more", reason)

    def test_descriptor_that_is_not_an_object(self) -> None:
        for text in ("[]", "5", '"text"', "null"):
            with self.subTest(text):
                (self.roots[0] / "bad").mkdir(exist_ok=True)
                (self.roots[0] / "bad" / "block.json").write_text(text, encoding="utf-8")
                self.assert_only_bad_is_rejected("object")

    def test_required_fields_come_from_the_schema(self) -> None:
        for field in SCHEMA["required"]:
            with self.subTest(field):
                incomplete = descriptor("bad")
                del incomplete[field]
                (self.roots[0] / "bad").mkdir(exist_ok=True)
                (self.roots[0] / "bad" / "block.json").write_text(json.dumps(incomplete), encoding="utf-8")
                self.assert_only_bad_is_rejected(field)

    def test_text_that_is_not_utf8(self) -> None:
        (self.roots[0] / "bad").mkdir()
        (self.roots[0] / "bad" / "block.json").write_bytes(b'{"name": "bad", "title": "\xff\xfe"}')
        self.assert_only_bad_is_rejected("utf-8")

    def test_lone_surrogate_escape(self) -> None:
        text = json.dumps(descriptor("bad", title="REPLACE")).replace('"REPLACE"', '"\\ud800"')
        (self.roots[0] / "bad").mkdir()
        (self.roots[0] / "bad" / "block.json").write_text(text, encoding="utf-8")
        self.assert_only_bad_is_rejected("")

    def test_numbers_outside_json(self) -> None:
        for number in NUMBERS_OUTSIDE_JSON:
            with self.subTest(number):
                text = json.dumps(descriptor("bad", version="REPLACE")).replace('"REPLACE"', number)
                (self.roots[0] / "bad").mkdir(exist_ok=True)
                (self.roots[0] / "bad" / "block.json").write_text(text, encoding="utf-8")
                self.assert_only_bad_is_rejected("")

    def test_nesting_deeper_than_the_parser_allows(self) -> None:
        depth = 100_000
        text = json.dumps(descriptor("bad", purpose="REPLACE")).replace('"REPLACE"', "[" * depth + "]" * depth)
        (self.roots[0] / "bad").mkdir()
        (self.roots[0] / "bad" / "block.json").write_text(text, encoding="utf-8")
        self.assert_only_bad_is_rejected("nested")

    def test_duplicate_name_keeps_the_first_root(self) -> None:
        write_block(self.roots[0], "same", title="First")
        write_block(self.roots[1], "same", title="Second")
        snapshot = self.load()
        self.assertIn("duplicate", snapshot.rejected[0].reason)
        self.assertEqual(snapshot.entries["same"].descriptor["title"], "First")

    def test_byte_order_mark_is_accepted(self) -> None:
        write_block(self.roots[0], "marked", encoding="utf-8-sig", title="Ação")
        snapshot = self.load()
        self.assertEqual(snapshot.rejected, [])
        self.assertEqual(snapshot.entries["marked"].descriptor["title"], "Ação")

    def test_directories_without_descriptor_and_hidden_ones_are_skipped(self) -> None:
        (self.roots[0] / "plain").mkdir()
        write_block(self.roots[0], ".hidden")
        (self.roots[0] / "file.txt").write_text("x", encoding="utf-8")
        snapshot = self.load()
        self.assertEqual((snapshot.entries, snapshot.rejected), ({}, []))


class TestLoadTimeSchemaValidation(unittest.TestCase):
    def test_every_keyword_of_the_block_schema_is_enforced(self) -> None:
        def keywords(node: Any, is_schema: bool = True) -> set[str]:
            if isinstance(node, list):
                return set().union(*(keywords(item) for item in node))
            if not isinstance(node, dict):
                return set()
            if not is_schema:  # a map of property names to schemas
                return set().union(*(keywords(item) for item in node.values()))
            found = set(node)
            for name, value in node.items():
                if name not in ("enum", "const", "required"):
                    found |= keywords(value, is_schema=name != "properties")
            return found

        used = keywords(SCHEMA)
        self.assertLessEqual({"oneOf", "pattern", "minItems", "additionalProperties"}, used)
        self.assertEqual(used - ANNOTATION_KEYWORDS - SUPPORTED_KEYWORDS, set())

    def test_verdict_equals_the_reference_validator(self) -> None:
        candidates = [descriptor("good")]
        candidates += [descriptor("bad", **changes) for variants in SCHEMA_VIOLATIONS.values() for changes in variants]
        for index, candidate in enumerate(candidates):
            if candidate["version"] == "1.0.0\n":
                continue  # the reference validator keeps the Python meaning of "$"
            with self.subTest(candidate=index):
                self.assertEqual(schema_violations(candidate, SCHEMA) == [], violations(candidate, SCHEMA) == [])

    def test_own_descriptor_is_valid(self) -> None:
        own = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_violations(own, SCHEMA), [])


class TestRoots(WithRoots):
    def test_missing_root_does_not_take_the_others_down(self) -> None:
        write_block(self.roots[0], "good")
        self.roots[1].rmdir()
        service = self.service()
        healthy, body = service.health()
        self.assertEqual((healthy, body["status"]), (True, "degraded"))
        self.assertIn("root", body["rejected"][0]["reason"])
        self.assertEqual([item["name"] for item in service.search()], ["good"])

    def test_root_that_is_a_file_is_rejected(self) -> None:
        write_block(self.roots[0], "good")
        self.roots[1].rmdir()
        self.roots[1].write_text("x", encoding="utf-8")
        self.assertIn("root", self.load().rejected[0].reason)

    def test_no_readable_root_is_unavailable(self) -> None:
        for root in self.roots:
            root.rmdir()
        healthy, body = self.service().health()
        self.assertEqual((healthy, body["status"], len(body["rejected"])), (False, "unavailable", 2))

    def test_entry_point_refuses_to_start_on_a_nonexistent_root(self) -> None:
        missing = self.roots[0] / "missing"
        config = self.roots[0] / "config.json"
        config.write_text(json.dumps({"roots": [str(self.roots[1]), str(missing)]}), encoding="utf-8")
        for mode in ("http", "mcp"):
            stderr = io.StringIO()
            with self.subTest(mode), redirect_stderr(stderr), refuse_to_start():
                self.assertEqual(main([mode, "--config", str(config)]), INVALID_CONFIG_EXIT)
            record = json.loads(stderr.getvalue())
            self.assertEqual((record["level"], record["roots"]), ("error", [str(missing)]))


class TestContracts(WithRoots):
    def test_two_contracts_of_the_same_type(self) -> None:
        contracts = [API_CONTRACT, {"name": "destination", "type": "openapi", "path": "contracts/destination.json"}]
        block_dir = write_block(self.roots[0], "block", contracts=contracts)
        (block_dir / "contracts" / "openapi.json").write_text('{"which": "api"}', encoding="utf-8")
        (block_dir / "contracts" / "destination.json").write_text('{"which": "destination"}', encoding="utf-8")
        service = self.service()
        self.assertEqual(service.get_contract("block", "api"), {"which": "api"})
        self.assertEqual(service.get_contract("block", "destination"), {"which": "destination"})

    def test_unreadable_contract_fails_alone(self) -> None:
        bodies = {
            "good": '{"openapi": "3.1.0"}',
            "broken": "{",
            "list": "[]",
            "binary": None,
            "deep": "[" * 100_000 + "]" * 100_000,
            **{f"number{index}": f'{{"value": {number}}}' for index, number in enumerate(NUMBERS_OUTSIDE_JSON)},
        }
        names = [*bodies, "absent"]
        contracts = [{"name": name, "type": "openapi", "path": f"contracts/{name}.json"} for name in names]
        block_dir = write_block(self.roots[0], "block", contracts=contracts)
        for name, body in bodies.items():
            target = block_dir / "contracts" / f"{name}.json"
            target.write_bytes(b"\xff\xfe{}" if body is None else body.encode("utf-8"))
        service = self.service()
        self.assertEqual(service.get_contract("block", "good"), {"openapi": "3.1.0"})
        for name in names[1:]:
            with self.subTest(name):
                with self.assertRaises(ContractUnavailableError) as caught:
                    service.get_contract("block", name)
                self.assertEqual(caught.exception.declared_contracts, names)


if __name__ == "__main__":
    unittest.main()
