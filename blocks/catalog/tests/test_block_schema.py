"""contracts/block.schema.json must accept real descriptors and reject malformed ones."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from tests.schema_validator import is_valid, violations

BLOCK_ROOT = Path(__file__).resolve().parents[1]
BLOCK_SCHEMA = json.loads((BLOCK_ROOT / "contracts" / "block.schema.json").read_text(encoding="utf-8"))
OWN_DESCRIPTOR = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))


def descriptor_with(path: tuple, value: object) -> dict:
    changed = copy.deepcopy(OWN_DESCRIPTOR)
    target = changed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return changed


class TestBlockSchema(unittest.TestCase):
    def test_own_descriptor_is_valid(self) -> None:
        self.assertEqual(violations(OWN_DESCRIPTOR, BLOCK_SCHEMA), [])

    def test_optional_dependencies_accepts_root_module_names(self) -> None:
        for value in ([], ["boto3"], ["boto3", "botocore"]):
            with self.subTest(value=value):
                self.assertTrue(is_valid(descriptor_with(("optional_dependencies",), value), BLOCK_SCHEMA))

    def test_optional_dependencies_rejects_anything_else(self) -> None:
        for value in ("boto3", [3], [""], ["boto3.session"], ["google-cloud"], {"boto3": "1.0"}, None):
            with self.subTest(value=value):
                self.assertFalse(is_valid(descriptor_with(("optional_dependencies",), value), BLOCK_SCHEMA))

    def test_unknown_properties_are_rejected_at_every_level(self) -> None:
        paths = [
            ("surprise",),
            ("owner_team", "surprise"),
            ("contracts", 0, "surprise"),
            ("configuration", "surprise"),
            ("failure_modes", "surprise"),
            ("portability", "surprise"),
            ("infrastructure", "surprise"),
            ("i18n", "surprise"),
            ("i18n", "pt-BR", "surprise"),
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertFalse(is_valid(descriptor_with(path, "x"), BLOCK_SCHEMA))

    def test_portability_exception_object_is_closed(self) -> None:
        exception = {"provider": "aws", "reason": "managed queue", "exit_cost": "rewrite adapter"}
        self.assertTrue(is_valid(descriptor_with(("portability", "exception"), exception), BLOCK_SCHEMA))
        exception["surprise"] = "x"
        self.assertFalse(is_valid(descriptor_with(("portability", "exception"), exception), BLOCK_SCHEMA))

    def test_wrong_types_are_rejected(self) -> None:
        cases = [
            (("keywords",), "catalog"),
            (("keywords",), []),
            (("when_to_use",), 5),
            (("uses",), "idempotency"),
            (("uses",), ["Not A Block"]),
            (("health_endpoint",), "health"),
            (("run_command",), ["python"]),
            (("configuration", "schema"), 5),
            (("configuration", "environment_variables"), ["catalog_port"]),
            (("configuration", "environment_variables"), "CATALOG_PORT"),
            (("infrastructure", "terraform"), False),
            (("portability", "local_mode_depends_on_provider"), "no"),
            (("contracts", 0, "path"), 5),
            (("contracts", 0, "path"), "../other/contract.json"),
            (("contracts", 0, "path"), "/etc/passwd"),
            (("contracts", 0, "path"), "contracts\\openapi.json"),
            (("contracts", 0, "type"), "graphql"),
            (("i18n", "pt-BR", "keywords"), "catalogo"),
            (("version",), "2.0"),
            (("schema",), "block/1"),
        ]
        for path, value in cases:
            with self.subTest(path=path, value=value):
                self.assertFalse(is_valid(descriptor_with(path, value), BLOCK_SCHEMA))

    def test_missing_required_field_is_rejected(self) -> None:
        for name in BLOCK_SCHEMA["required"]:
            with self.subTest(name=name):
                incomplete = copy.deepcopy(OWN_DESCRIPTOR)
                del incomplete[name]
                self.assertFalse(is_valid(incomplete, BLOCK_SCHEMA))


if __name__ == "__main__":
    unittest.main()
