"""R01 (structure), R02 (descriptor against block.schema.json), R10 and R13 (examples against the config schema)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.fixtures import make_valid_block
from verifier.jsonschema import validate
from verifier.rules import (
    BUNDLED_SCHEMA_PATH,
    load_block_schema,
    r01_structure,
    r02_descriptor,
    r10_uses_existing,
    r13_examples_valid_json,
    verify_all,
)

REPO_BLOCKS = Path(__file__).resolve().parents[3] / "blocks"
SCHEMA = json.loads(BUNDLED_SCHEMA_PATH.read_text(encoding="utf-8"))


class RuleCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def details(self, rule, files: dict[str, str] | None = None, descriptor: dict | None = None) -> list[str]:
        block_dir = make_valid_block(self.root, files=files, descriptor=descriptor)
        return [v.detail for v in rule(block_dir, SCHEMA, {"sample", "other"})]

    def assert_one(self, details: list[str], fragment: str) -> None:
        self.assertTrue(any(fragment in d for d in details), f"{fragment!r} not reported in {details}")


class TestR01Structure(RuleCase):
    def test_valid_block_has_no_violation(self) -> None:
        self.assertEqual(self.details(r01_structure), [])

    def test_required_file_with_only_whitespace(self) -> None:
        for rel in ("SPEC.md", "README.pt-BR.md", "CHANGELOG.md", "sample/bootstrap.py", "sample/__main__.py"):
            with self.subTest(rel), tempfile.TemporaryDirectory() as tmp:
                block_dir = make_valid_block(Path(tmp), files={rel: " \n"})
                details = [v.detail for v in r01_structure(block_dir, SCHEMA, set())]
                self.assertEqual(details, [f"empty file {rel}"])

    def test_block_without_test_module(self) -> None:
        block_dir = make_valid_block(self.root)
        (block_dir / "tests" / "test_sample.py").unlink()
        details = [v.detail for v in r01_structure(block_dir, SCHEMA, set())]
        self.assert_one(details, "no tests/test_*.py defines a test function")

    def test_test_module_without_test_function(self) -> None:
        for source in ("def helper():\n    pass\n", "tested = 1\n", "def test_broken(:\n"):
            with self.subTest(source), tempfile.TemporaryDirectory() as tmp:
                block_dir = make_valid_block(Path(tmp), files={"tests/test_sample.py": source})
                details = [v.detail for v in r01_structure(block_dir, SCHEMA, set())]
                self.assert_one(details, "no tests/test_*.py defines a test function")

    def test_unknown_layer_directory_in_the_package(self) -> None:
        details = self.details(r01_structure, files={"sample/services/logic.py": "X = 1\n"})
        self.assertEqual(details, ["unknown layer directory sample/services/"])

    def test_cache_directory_is_not_a_layer(self) -> None:
        self.assertEqual(self.details(r01_structure, files={"sample/__pycache__/x.pyc": "x"}), [])


class TestR02Descriptor(RuleCase):
    def test_valid_descriptor(self) -> None:
        self.assertEqual(self.details(r02_descriptor), [])

    def test_schema_violations_are_reported_with_their_location(self) -> None:
        cases = {
            "$.title": {"title": 7},
            "$.shape": {"shape": "library"},
            "$.status": {"status": ["stable"]},
            "$.name": {"name": "Sample Block"},
            "$.schema": {"schema": "block/1"},
            "$.unknown_field": {"unknown_field": 1},
            "$.contracts": {"contracts": []},
            "$.contracts[0]": {"contracts": [{"name": "api", "type": "openapi"}]},
            "$.contracts[0].type": {"contracts": [{"name": "api", "type": ["openapi"], "path": "contracts/a.json"}]},
            "$.contracts[0].path": {"contracts": [{"name": "api", "type": "openapi", "path": "../outside.json"}]},
            "$.uses[0]": {"uses": [{"block": "other"}]},
            "$.owner_team.extra": {"owner_team": {"name": "a", "contact": "b", "extra": 1}},
            "$.portability.exception": {"portability": {"local_mode_depends_on_provider": False, "exception": {"provider": "x"}}},
            "$.portability.local_mode_depends_on_provider": {"portability": {"local_mode_depends_on_provider": 0, "exception": None}},
            "$.i18n.pt-BR.keywords": {"i18n": {"pt-BR": {"title": "a", "purpose": "b", "keywords": []}}},
            "$.optional_dependencies[0]": {"optional_dependencies": ["boto3.session"]},
        }
        for location, override in cases.items():
            with self.subTest(location), tempfile.TemporaryDirectory() as tmp:
                block_dir = make_valid_block(Path(tmp), descriptor=override)
                violations = r02_descriptor(block_dir, SCHEMA, set())
                self.assertTrue(violations, f"{override} accepted")
                self.assertTrue(any(v.detail.startswith(f"{location}:") for v in violations), [v.detail for v in violations])
                self.assertTrue(all(v.rule == "R02" and v.file == "block.json" for v in violations))

    def test_missing_required_field(self) -> None:
        block_dir = make_valid_block(self.root)
        descriptor = json.loads((block_dir / "block.json").read_text(encoding="utf-8"))
        del descriptor["owner_team"]
        (block_dir / "block.json").write_text(json.dumps(descriptor), encoding="utf-8")
        details = [v.detail for v in r02_descriptor(block_dir, SCHEMA, set())]
        self.assertEqual(details, ["$: missing required property 'owner_team'"])

    def test_descriptor_that_is_not_an_object(self) -> None:
        block_dir = make_valid_block(self.root)
        (block_dir / "block.json").write_text("[]", encoding="utf-8")
        self.assertEqual(len(r02_descriptor(block_dir, SCHEMA, set())), 1)

    def test_bundled_schema_equals_the_catalog_schema(self) -> None:
        catalog = json.loads((REPO_BLOCKS / "catalog/contracts/block.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(SCHEMA, catalog)

    def test_schema_comes_from_the_catalog_block_when_present(self) -> None:
        target = self.root / "catalog" / "contracts"
        target.mkdir(parents=True)
        (target / "block.schema.json").write_text('{"type": "object", "title": "local"}', encoding="utf-8")
        self.assertEqual(load_block_schema(self.root)["title"], "local")

    def test_bundled_schema_is_used_without_a_catalog_block(self) -> None:
        make_valid_block(self.root)
        self.assertEqual(load_block_schema(self.root), SCHEMA)
        self.assertEqual([v for v in verify_all(self.root) if v.rule == "R02"], [])

    def test_unreadable_catalog_schema_is_a_violation(self) -> None:
        target = self.root / "catalog" / "contracts"
        target.mkdir(parents=True)
        (target / "block.schema.json").write_text("{not json", encoding="utf-8")
        violations = verify_all(self.root)
        self.assertEqual([(v.block, v.rule) for v in violations], [("catalog", "R02")])


class TestR10Uses(RuleCase):
    def test_unhashable_items_are_reported_not_raised(self) -> None:
        details = self.details(r10_uses_existing, descriptor={"uses": [{"block": "other"}, ["other"], 3]})
        self.assertEqual(len(details), 3)

    def test_known_block_is_accepted(self) -> None:
        self.assertEqual(self.details(r10_uses_existing, descriptor={"uses": ["other"]}), [])


class TestR13Examples(RuleCase):
    def test_valid_example(self) -> None:
        self.assertEqual(self.details(r13_examples_valid_json), [])

    def test_example_violating_the_config_schema(self) -> None:
        cases = {"$.port": '{"port": "8080"}', "$.debug": '{"port": 1, "debug": true}', "$": "{}"}
        for location, text in cases.items():
            with self.subTest(location), tempfile.TemporaryDirectory() as tmp:
                block_dir = make_valid_block(Path(tmp), files={"examples/custom.config.json": text})
                violations = r13_examples_valid_json(block_dir, SCHEMA, set())
                self.assertEqual([v.file for v in violations], ["examples/custom.config.json"])
                self.assertIn(f"{location}:", violations[0].detail)

    def test_nested_json_is_only_parsed(self) -> None:
        files = {"examples/templates/a/template.json": '{"anything": 1}'}
        self.assertEqual(self.details(r13_examples_valid_json, files=files), [])

    def test_block_without_config_schema_only_needs_parseable_examples(self) -> None:
        descriptor = {"configuration": {"schema": None}}
        self.assertEqual(self.details(r13_examples_valid_json, files={"examples/x.json": '{"a": 1}'}, descriptor=descriptor), [])

    def test_unparseable_example(self) -> None:
        details = self.details(r13_examples_valid_json, files={"examples/x.json": "{"})
        self.assert_one(details, "invalid JSON example examples/x.json")


class TestJsonSchemaValidator(unittest.TestCase):
    def assert_valid(self, instance, schema) -> None:
        self.assertEqual(validate(instance, schema), [])

    def assert_invalid(self, instance, schema) -> None:
        self.assertTrue(validate(instance, schema), f"{instance!r} accepted by {schema}")

    def test_types(self) -> None:
        self.assert_valid(1, {"type": "integer"})
        self.assert_valid(1.0, {"type": "integer"})
        self.assert_valid(1.5, {"type": "number"})
        self.assert_valid(None, {"type": ["string", "null"]})
        self.assert_invalid(True, {"type": "integer"})
        self.assert_invalid(False, {"type": "number"})
        self.assert_invalid(1.5, {"type": "integer"})
        self.assert_invalid(1, {"type": "boolean"})
        self.assert_invalid([], {"type": "object"})
        self.assert_invalid("a", {"type": ["integer", "null"]})

    def test_const_and_enum_do_not_confuse_booleans_with_numbers(self) -> None:
        self.assert_valid(1, {"enum": [1, 2]})
        self.assert_invalid(True, {"enum": [1, 2]})
        self.assert_invalid(0, {"const": False})
        self.assert_invalid({"a": 1}, {"enum": ["a"]})

    def test_strings(self) -> None:
        self.assert_valid("ab", {"pattern": "^a", "minLength": 2, "maxLength": 2})
        self.assert_invalid("ba", {"pattern": "^a"})
        self.assert_invalid("a", {"minLength": 2})
        self.assert_invalid("abc", {"maxLength": 2})
        self.assert_valid(5, {"pattern": "^a", "minLength": 2})

    def test_numbers(self) -> None:
        self.assert_valid(5, {"minimum": 5, "maximum": 5})
        self.assert_invalid(4, {"minimum": 5})
        self.assert_invalid(6, {"maximum": 5})
        self.assert_invalid(0, {"exclusiveMinimum": 0})
        self.assert_invalid(1, {"exclusiveMaximum": 1})

    def test_objects(self) -> None:
        schema = {"required": ["a"], "properties": {"a": {"type": "string"}}, "additionalProperties": False}
        self.assert_valid({"a": "x"}, schema)
        self.assert_invalid({}, schema)
        self.assert_invalid({"a": 1}, schema)
        self.assert_invalid({"a": "x", "b": 1}, schema)
        self.assert_invalid({"b": 1}, {"additionalProperties": {"type": "string"}})
        self.assert_invalid({}, {"minProperties": 1})

    def test_arrays(self) -> None:
        self.assert_valid(["a"], {"items": {"type": "string"}, "minItems": 1})
        self.assert_invalid([], {"minItems": 1})
        self.assert_invalid(["a", 1], {"items": {"type": "string"}})
        self.assert_invalid([1, 2], {"maxItems": 1})

    def test_combinators(self) -> None:
        either = [{"required": ["a"]}, {"required": ["b"]}]
        self.assert_valid({"a": 1}, {"oneOf": either})
        self.assert_invalid({"a": 1, "b": 1}, {"oneOf": either})
        self.assert_invalid({}, {"oneOf": either})
        self.assert_valid({"a": 1, "b": 1}, {"anyOf": either})
        self.assert_invalid({}, {"anyOf": either})
        self.assert_invalid({"a": 1}, {"allOf": either})
        self.assert_invalid({"a": 1}, {"not": {"required": ["a"]}})

    def test_local_references(self) -> None:
        schema = {"$defs": {"port": {"type": "integer"}}, "properties": {"p": {"$ref": "#/$defs/port"}}}
        self.assert_valid({"p": 1}, schema)
        self.assert_invalid({"p": "1"}, schema)
        self.assert_invalid({"p": 1}, {"properties": {"p": {"$ref": "#/$defs/missing"}}})

    def test_errors_carry_the_location(self) -> None:
        schema = {"properties": {"a": {"items": {"type": "string"}}}}
        self.assertEqual(validate({"a": ["x", 2]}, schema), ["$.a[1]: expected type string"])

    def test_malformed_schema_never_raises(self) -> None:
        for schema in ({"pattern": "("}, {"type": 5}, {"properties": []}, {"required": 3}, {"enum": 1}, {"items": 4}, 7):
            with self.subTest(schema=schema):
                self.assertTrue(validate({"a": [1]}, schema) or validate("x", schema) or validate([1], schema))


if __name__ == "__main__":
    unittest.main()
