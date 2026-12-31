"""Block-controlled input that used to crash or hang the verifier is reported as a violation instead."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from tests.fixtures import make_valid_block
from verifier.jsonschema import validate
from verifier.rules import verify_all

DEEP = 200_000
DEEP_JSON = "[" * DEEP + "]" * DEEP
DEEP_EXPRESSION = "value = " + "+".join(["1"] * DEEP) + "\n"
TIME_LIMIT_SECONDS = 20


def finishes(function, *args):
    """Result of ``function(*args)``, or fail when it is still running after the time limit."""
    box: list = []
    worker = threading.Thread(target=lambda: box.append(function(*args)), daemon=True)
    worker.start()
    worker.join(TIME_LIMIT_SECONDS)
    if worker.is_alive():
        raise AssertionError(f"still running after {TIME_LIMIT_SECONDS}s")
    return box[0]


class TestSchemaValidatorNeverRaisesNorHangs(unittest.TestCase):
    def test_required_item_that_is_not_a_string(self) -> None:
        for required in ([["roots"]], [{"a": 1}], [1], [None]):
            with self.subTest(required=required):
                self.assertEqual(validate({"roots": []}, {"required": required}), ["$: schema required must be a list of strings"])

    def test_reference_cycle_is_reported(self) -> None:
        cyclic = (
            {"allOf": [{"$ref": "#"}, {"$ref": "#"}]},
            {"$ref": "#"},
            {"$defs": {"a": {"anyOf": [{"$ref": "#/$defs/b"}, {"$ref": "#/$defs/b"}]}, "b": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"},
        )
        for schema in cyclic:
            with self.subTest(schema=schema):
                errors = finishes(validate, {"port": 1}, schema)
                self.assertTrue(any("cyclic $ref" in error for error in errors), errors)

    def test_recursive_schema_that_consumes_the_instance_is_valid(self) -> None:
        tree = {"type": "object", "properties": {"children": {"type": "array", "items": {"$ref": "#"}}}}
        self.assertEqual(validate({"children": [{"children": [{}]}, {}]}, tree), [])
        self.assertEqual(validate({"children": [{"children": [3]}]}, tree), ["$.children[0].children[0]: expected type object"])

    def test_reference_fan_out_without_a_cycle_is_bounded(self) -> None:
        levels = 40
        defs = {f"l{n}": {"allOf": [{"$ref": f"#/$defs/l{n + 1}"}, {"$ref": f"#/$defs/l{n + 1}"}]} for n in range(levels)}
        defs[f"l{levels}"] = {"type": "object"}
        errors = finishes(validate, {}, {"$defs": defs, "$ref": "#/$defs/l0"})
        self.assertEqual(len(errors), 1, errors[:3])
        self.assertIn("too much work", errors[0])

    def test_deeply_nested_const_is_reported(self) -> None:
        deep: list = []
        for _ in range(DEEP):
            deep = [deep]
        errors = validate(deep, {"const": deep})
        self.assertEqual(len(errors), 1)
        self.assertIn("nested too deeply", errors[0])


class TestVerifierSurvivesHostileBlockFiles(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def violations(self, files: dict[str, str]) -> list:
        block_dir = make_valid_block(self.root)
        for rel, text in files.items():
            (block_dir / rel).write_text(text, encoding="utf-8")
        return finishes(verify_all, self.root)

    def assert_reported(self, files: dict[str, str], rule: str, fragment: str) -> None:
        found = self.violations(files)
        matching = [v for v in found if v.rule == rule and fragment in v.detail]
        self.assertTrue(matching, f"no {rule} violation with {fragment!r} in {[(v.rule, v.detail[:80]) for v in found]}")

    def test_valid_fixture_is_clean(self) -> None:
        self.assertEqual(self.violations({}), [])

    def test_config_schema_with_unhashable_required_item(self) -> None:
        schema = {"type": "object", "required": [["port"]]}
        self.assert_reported({"contracts/config.schema.json": json.dumps(schema)}, "R13", "required must be a list of strings")

    def test_config_schema_that_references_itself(self) -> None:
        schema = {"allOf": [{"$ref": "#"}, {"$ref": "#"}]}
        self.assert_reported({"contracts/config.schema.json": json.dumps(schema)}, "R13", "cyclic $ref")

    def test_deeply_nested_descriptor(self) -> None:
        self.assert_reported({"block.json": DEEP_JSON}, "R02", "block.json missing or unreadable")

    def test_deeply_nested_example(self) -> None:
        self.assert_reported({"examples/minimal.config.json": DEEP_JSON}, "R13", "invalid JSON example")

    def test_deeply_nested_contract(self) -> None:
        self.assert_reported({"contracts/openapi.json": DEEP_JSON}, "R05", "unreadable JSON file")

    def test_deeply_nested_config_schema(self) -> None:
        self.assert_reported({"contracts/config.schema.json": DEEP_JSON}, "R05", "unreadable JSON file")

    def test_python_file_too_deep_to_compile(self) -> None:
        self.assert_reported({"sample/domain/deep.py": DEEP_EXPRESSION}, "R06", "cannot be parsed")

    def test_contract_nested_beyond_the_interpreter_stack(self) -> None:
        depth = 3000
        nested = '{"a":' * depth + "1" + "}" * depth
        found = self.violations({"contracts/openapi.json": nested})
        self.assertTrue([v for v in found if v.rule == "R05"], found)

    def test_unreadable_catalog_schema_nesting(self) -> None:
        target = self.root / "catalog" / "contracts"
        target.mkdir(parents=True)
        (target / "block.schema.json").write_text(DEEP_JSON, encoding="utf-8")
        self.assertEqual([(v.block, v.rule) for v in finishes(verify_all, self.root)], [("catalog", "R02")])


if __name__ == "__main__":
    unittest.main()
