"""Regression tests for the second hostile audit: root re-exports, domain I/O, facade contracts and hostile schemas."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.fixtures import CONFIG_SCHEMA, OPENAPI, make_valid_block
from tests.test_hostile_input import TestVerifierSurvivesHostileBlockFiles, finishes
from tests.test_import_rules import ImportRuleCase
from tests.test_structure_and_schema import SCHEMA, RuleCase
from verifier.__main__ import main
from verifier.jsonschema import validate
from verifier.rules import r02_descriptor, r05_contract_paths, r06_block_isolation, r11_hexagonal_boundaries, verify_all

REEXPORT = 'BLOCK_NAME = "sample"\nfrom .adapters.outbound import store as repo\n'
STORE = {"sample/adapters/outbound/store.py": "VALUE = 1\n"}


class TestR11PackageRootReExport(ImportRuleCase):
    def r11_files(self, files: dict[str, str]) -> list[str]:
        return [v.file for v in self.run_rule(r11_hexagonal_boundaries, files)]

    def test_inner_layer_may_not_import_a_name_the_root_re_exports(self) -> None:
        for source in ("from sample import repo\n", "from .. import repo as again\n"):
            for layer in ("domain", "ports", "application"):
                with self.subTest(source=source, layer=layer):
                    bad = f"sample/{layer}/p.py"
                    self.assertIn(bad, self.r11_files({bad: source, "sample/__init__.py": REEXPORT, **STORE}))
                    self.setUp()

    def test_root_name_that_is_not_a_plain_constant_is_refused(self) -> None:
        root = "import json\nBLOCK_NAME = 'sample'\nLOADER = json.loads\n"
        files = {"sample/domain/p.py": "from sample import LOADER\n", "sample/__init__.py": root}
        self.assertIn("sample/domain/p.py", self.r11_files(files))

    def test_package_root_may_not_import_adapters_or_application(self) -> None:
        sources = (
            "from .adapters.outbound import store as repo\n",
            "from . import adapters\n",
            "from sample.application import service\n",
            "import sample.adapters.outbound.store\n",
        )
        for source in sources:
            with self.subTest(source=source):
                files = {"sample/__init__.py": source, **STORE, "sample/application/service.py": "X = 1\n"}
                violations = self.run_rule(r11_hexagonal_boundaries, files)
                self.assertEqual([(v.file, v.line) for v in violations], [("sample/__init__.py", 1)])
                self.setUp()

    def test_plain_constants_of_the_root_stay_importable(self) -> None:
        root = '"""Doc."""\n\nVERSION = "1.0.0"\nBLOCK_NAME: str = "sample"\n'
        files = {"sample/domain/ok.py": "from sample import BLOCK_NAME, VERSION\n", "sample/__init__.py": root}
        self.assert_clean(r11_hexagonal_boundaries, files)


class TestR11DomainPerformsNoIO(ImportRuleCase):
    def test_builtin_io_calls_in_the_domain(self) -> None:
        for call in ("open('x')", "print('x')", "input()"):
            with self.subTest(call=call):
                self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": f"def run():\n    return {call}\n"})
                self.setUp()

    def test_io_modules_in_the_domain(self) -> None:
        modules = ("io", "tempfile", "glob", "smtplib", "ftplib", "asyncio", "selectors", "logging.handlers")
        for module in modules:
            with self.subTest(module=module):
                self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": f"import {module}\n"})
                self.setUp()
        for source in ("from logging import handlers\n", "from logging.handlers import SocketHandler\n", "from io import StringIO\n"):
            with self.subTest(source=source):
                self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": source})
                self.setUp()

    def test_pure_modules_and_other_layers_are_not_flagged(self) -> None:
        pure = "import logging\nimport re\nfrom pathlib import Path\n\n\ndef opened(thing):\n    return thing.open()\n"
        self.assert_clean(r11_hexagonal_boundaries, {"sample/domain/ok.py": pure})
        self.setUp()
        self.assert_clean(r11_hexagonal_boundaries, {"sample/application/ok.py": "import io\n\nprint(open)\n"})


class TestR06PlainLoaders(ImportRuleCase):
    def test_stdlib_loaders_used_by_the_audit(self) -> None:
        sources = (
            "import pydoc\nOTHER = pydoc.locate('other.domain')\n",
            "from pydoc import locate\n",
            "import runpy\n",
            "import pkgutil\n",
            "import zipimport\n",
        )
        for source in sources:
            with self.subTest(source=source):
                self.assert_flags(r06_block_isolation, {"sample/domain/p.py": source})
                self.setUp()

    def test_source_encoding_cookie_other_than_utf8_ascii_or_latin1(self) -> None:
        hidden = "# -*- coding: utf-7 -*-\nX = 1  # +AAo-import other.domain\n"
        violations = self.run_rule(r06_block_isolation, {"sample/domain/p.py": hidden})
        self.assertTrue([v for v in violations if v.file == "sample/domain/p.py" and "encoding" in v.detail], violations)
        self.setUp()
        second_line = "#!/usr/bin/env python\n# vim: set fileencoding=cp1252 :\nX = 1\n"
        self.assertTrue(self.run_rule(r06_block_isolation, {"sample/domain/p.py": second_line}))
        self.setUp()
        self.assertTrue(self.run_rule(r06_block_isolation, {"sample/domain/p.py": "# coding: no-such-codec\nX = 1\n"}))

    def test_accepted_encoding_cookies(self) -> None:
        for cookie in ("utf-8", "UTF8", "ascii", "latin-1", "iso-8859-1"):
            with self.subTest(cookie=cookie):
                self.assert_clean(r06_block_isolation, {"sample/domain/p.py": f"# -*- coding: {cookie} -*-\nX = 1\n"})
                self.setUp()


class TestSchemaValidatorBoundsNumbersAndPatterns(unittest.TestCase):
    def test_huge_integer_is_an_integer_and_never_raises(self) -> None:
        huge = 10**400
        self.assertEqual(validate(huge, {"type": "integer"}), [])
        self.assertEqual(validate(huge, {"type": "number"}), [])
        self.assertEqual(validate(huge, {"type": "integer", "maximum": 65535}), ["$: greater than 65535"])
        self.assertEqual(validate(-huge, {"type": "integer", "minimum": 0.5}), ["$: less than 0.5"])
        self.assertEqual(validate(huge, {"const": 1.5}), ["$: must be 1.5"])
        self.assertEqual(validate(1.0, {"type": "integer"}), [])
        self.assertEqual(validate(1.5, {"type": "integer"}), ["$: expected type integer"])
        self.assertEqual(validate(True, {"type": "integer"}), ["$: expected type integer"])

    def test_pattern_that_backtracks_catastrophically_is_refused_not_run(self) -> None:
        value = "a" * 40 + "!"
        for pattern in ("^(a+)+$", "(a*)*b", "^(a|b+)+$", "^((ab)+)*$", "(?:a+){2,}$", "^(\\w+\\s?)+$", "(x+x+)+y", "^(a{1,9}){9}$", "^((a{1,3}){3}){3}$"):
            with self.subTest(pattern=pattern):
                errors = finishes(validate, value, {"type": "string", "pattern": pattern})
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("pattern too complex to verify", errors[0])

    def test_backreference_and_long_pattern_are_refused(self) -> None:
        for pattern in ("^(a)\\1$", "^(?P<x>a)(?P=x)$", "^(a)?(?(1)b|c)$", "a" * 257):
            with self.subTest(pattern=pattern[:20]):
                errors = validate("aa", {"pattern": pattern})
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("pattern too complex to verify", errors[0])

    def test_pattern_is_refused_even_when_the_value_is_not_a_string(self) -> None:
        self.assertIn("pattern too complex to verify", validate(1, {"pattern": "^(a+)+$"})[0])

    def test_pattern_is_never_run_on_a_string_longer_than_the_limit(self) -> None:
        self.assertEqual(validate("a" * 4096, {"pattern": "^a+$"}), [])
        errors = validate("a" * 4097, {"pattern": "^a+$"})
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("longer than 4096 characters", errors[0])

    def test_ordinary_patterns_still_run(self) -> None:
        accepted = (
            ("^[a-z0-9][a-z0-9.-]{0,62}$", "orders.v1"),
            ("^https?://[^/?#\\s]+\\S*$", "http://localhost:8080/x"),
            ("^[a-z]{2}(-[a-z]+)+-[0-9]{1,2}$", "us-east-1"),
            ("^(0|[1-9]\\d*)\\.(0|[1-9]\\d*)$", "1.20"),
            ("^[^\\u0000]+$", "blocks"),
            ("\\S", " x "),
            ("^(\\d{1,3}\\.){3}\\d{1,3}$", "10.0.0.1"),
        )
        for pattern, value in accepted:
            with self.subTest(pattern=pattern):
                self.assertEqual(validate(value, {"pattern": pattern}), [])
                self.assertEqual(len(validate("", {"pattern": pattern})), 1)


class TestHostileSchemaInABlock(TestVerifierSurvivesHostileBlockFiles):
    def with_property(self, name: str, schema: dict, value) -> dict[str, str]:
        config = json.loads(json.dumps(CONFIG_SCHEMA))
        config["properties"][name] = schema
        return {
            "contracts/config.schema.json": json.dumps(config),
            "examples/minimal.config.json": json.dumps({"port": 8080, name: value}),
        }

    def test_huge_integer_in_an_example(self) -> None:
        self.assertEqual(self.violations(self.with_property("zz", {"type": "integer"}, 10**400)), [])

    def test_huge_integer_against_a_bound(self) -> None:
        self.assert_reported(self.with_property("zz", {"type": "integer", "maximum": 9}, 10**400), "R13", "greater than 9")

    def test_catastrophic_pattern_in_the_config_schema(self) -> None:
        files = self.with_property("zz", {"type": "string", "pattern": "^(a+)+$"}, "a" * 40 + "!")
        self.assert_reported(files, "R13", "pattern too complex to verify")

    def test_arithmetic_error_inside_a_rule_is_a_violation(self) -> None:
        import verifier.rules as rules

        def exploding(_block_dir, _schema, _names):
            raise OverflowError("int too large to convert to float")

        exploding.__name__ = "r13_exploding"
        original = rules.RULES[:]
        rules.RULES[12] = exploding
        self.addCleanup(lambda: rules.RULES.__setitem__(slice(None), original))
        found = self.violations({})
        self.assertEqual([(v.rule, v.detail) for v in found], [("R13", "rule could not be evaluated: OverflowError")])


class TestR05FacadeContracts(RuleCase):
    def r05(self, files: dict[str, str]) -> list[str]:
        return self.details(r05_contract_paths, files=files)

    def test_openapi_with_empty_paths(self) -> None:
        skeleton = {"openapi": "3.1.0", "info": {"title": "x", "version": "1"}, "paths": {}}
        self.assert_one(self.r05({"contracts/openapi.json": json.dumps(skeleton)}), "paths must declare at least one operation with responses")

    def test_openapi_whose_paths_declare_no_operation(self) -> None:
        for item in ({}, {"parameters": []}, {"get": {}}, {"get": {"responses": {}}}):
            with self.subTest(item=item):
                document = {**OPENAPI, "paths": {"/items": item}}
                self.assert_one(self.r05({"contracts/openapi.json": json.dumps(document)}), "at least one operation with responses")
                self.setUp()

    def test_config_schema_must_be_an_object_with_properties(self) -> None:
        for schema in ({}, {"type": "object"}, {"type": "object", "properties": {}}, {"properties": {"a": {}}}, {"type": "string", "properties": {"a": {}}}):
            with self.subTest(schema=schema):
                details = self.r05({"contracts/config.schema.json": json.dumps(schema), "examples/minimal.config.json": "{}"})
                self.assert_one(details, "contracts/config.schema.json: must declare type object with non-empty properties")
                self.setUp()

    def test_fixture_contracts_pass(self) -> None:
        self.assertEqual(self.r05({}), [])


class TestR02UsesTheBundledSchema(RuleCase):
    def catalog_schema(self, text: str) -> None:
        target = self.root / "catalog" / "contracts"
        target.mkdir(parents=True)
        (target / "block.schema.json").write_text(text, encoding="utf-8")

    def test_emptied_catalog_schema_does_not_disable_r02(self) -> None:
        make_valid_block(self.root, descriptor={"version": None, "status": "banana"})
        self.catalog_schema("{}")
        found = [(v.block, v.rule) for v in verify_all(self.root) if v.rule == "R02"]
        self.assertIn(("sample", "R02"), found)
        self.assertIn(("catalog", "R02"), found)

    def test_mismatch_with_the_bundled_copy_is_a_violation(self) -> None:
        make_valid_block(self.root)
        self.catalog_schema(json.dumps({**SCHEMA, "title": "edited"}))
        mismatch = [v for v in verify_all(self.root) if v.rule == "R02" and "differs from the copy bundled" in v.detail]
        self.assertEqual([(v.block, v.file) for v in mismatch], [("catalog", "contracts/block.schema.json")])

    def test_identical_catalog_schema_is_clean(self) -> None:
        make_valid_block(self.root)
        self.catalog_schema(json.dumps(SCHEMA, indent=4))
        self.assertEqual([v for v in verify_all(self.root) if v.rule == "R02" and v.block == "catalog" and "differs" in v.detail], [])
        block_dir = self.root / "sample"
        self.assertEqual(r02_descriptor(block_dir, SCHEMA, set()), [])


class TestExpectBlocks(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make_valid_block(self.root)

    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--blocks-dir", str(self.root), *args])
        return code, out.getvalue()

    def test_matching_count_passes(self) -> None:
        self.assertEqual(self.run_cli("--expect-blocks", "1")[0], 0)

    def test_different_count_exits_two(self) -> None:
        code, text = self.run_cli("--expect-blocks", "5")
        self.assertEqual(code, 2)
        self.assertIn("expected 5 blocks, found 1", text)

    def test_different_count_in_the_json_report(self) -> None:
        code, text = self.run_cli("--expect-blocks", "5", "--json")
        report = json.loads(text)
        self.assertEqual((code, report["ok"], report["error"]), (2, False, f"expected 5 blocks, found 1 in {self.root}"))

    def test_without_the_flag_the_count_is_not_checked(self) -> None:
        self.assertEqual(self.run_cli()[0], 0)


if __name__ == "__main__":
    unittest.main()
