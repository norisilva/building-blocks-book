"""R12, R15, R16, the command-line report and the one-failing-fixture-per-rule coverage."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.fixtures import PORTABILITY_EXCEPTION, README_EN, README_PT, TERRAFORM_FILES, VALID_DESCRIPTOR, make_valid_block
from verifier import rules
from verifier.__main__ import main

PT_I18N = VALID_DESCRIPTOR["i18n"]["pt-BR"]


class BlockCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_rule(self, rule, files=None, descriptor=None):
        block_dir = make_valid_block(self.root, files=files, descriptor=descriptor)
        return rule(block_dir, rules.load_block_schema(self.root), {"sample"})


class TestR12BilingualDocs(BlockCase):
    def details(self, files):
        return [v.detail for v in self.run_rule(rules.r12_bilingual_golden_path_docs, files=files)]

    def test_valid_docs_pass(self) -> None:
        self.assertEqual(self.details(None), [])

    def test_pt_headings_need_accents(self) -> None:
        plain = README_PT.replace("Propósito", "Proposito").replace("Níveis de Personalização", "Niveis de Personalizacao")
        details = self.details({"README.pt-BR.md": plain})
        self.assertEqual(len(details), 2, details)
        self.assertTrue(all("README.pt-BR.md" in d for d in details))

    def test_section_name_must_be_a_heading(self) -> None:
        prose = README_EN.replace("## Failure Modes", "Failure Modes are described elsewhere.")
        self.assertTrue(any("Failure Modes" in d for d in self.details({"README.md": prose})))

    def test_heading_inside_code_fence_does_not_count(self) -> None:
        fenced = README_EN.replace("## Failure Modes", "```\n## Failure Modes\n```")
        self.assertTrue(any("Failure Modes" in d for d in self.details({"README.md": fenced})))

    def test_heading_count_must_match(self) -> None:
        details = self.details({"README.pt-BR.md": README_PT + "\n## Extra\n\nTexto.\n"})
        self.assertTrue(any("headings" in d for d in details), details)

    def test_code_block_count_must_match(self) -> None:
        details = self.details({"SPEC.md": "# Sample\n\n```\ncode\n```\n", "SPEC.pt-BR.md": "# Amostra\n"})
        self.assertTrue(any("SPEC" in d and "code blocks" in d for d in details), details)

    def test_empty_translation(self) -> None:
        details = self.details({"SPEC.pt-BR.md": " \n"})
        self.assertTrue(any("SPEC.pt-BR.md" in d and "empty" in d for d in details), details)


class TestR15Ascii(BlockCase):
    def violations(self, files):
        return self.run_rule(rules.r15_english_ascii_source, files=files)

    def test_production_code_is_ascii_even_in_strings_and_comments(self) -> None:
        for source in ('X = "n\u00e3o"\n', "# coment\u00e1rio\nX = 1\n"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                block_dir = make_valid_block(Path(tmp), files={"sample/domain/model.py": source})
                found = rules.r15_english_ascii_source(block_dir, {}, set())
                self.assertEqual([(v.file, v.line) for v in found], [("sample/domain/model.py", 1)])

    def test_string_literals_under_tests_may_be_non_ascii(self) -> None:
        source = 'import unittest\n\nTEXT = "a\u00e7\u00e3o"\nMULTI = f"""\u00e9 {TEXT}\n\u00e3"""\n'
        self.assertEqual(self.violations({"tests/test_text.py": source}), [])

    def test_identifiers_and_comments_under_tests_stay_ascii(self) -> None:
        source = 'X = 1\n# coment\u00e1rio\nsa\u00edda = "ok"\n'
        found = self.violations({"tests/test_text.py": source})
        self.assertEqual([(v.file, v.line) for v in found], [("tests/test_text.py", 2), ("tests/test_text.py", 3)])

    def test_unparseable_test_file_with_non_ascii(self) -> None:
        found = self.violations({"tests/test_text.py": 'X = "\u00e3\n'})
        self.assertEqual(len(found), 1)


class TestR16DescriptorI18n(BlockCase):
    def details(self, pt):
        found = self.run_rule(rules.r16_bilingual_descriptor_i18n, descriptor={"i18n": {"pt-BR": pt}})
        return [v.detail for v in found]

    def test_valid(self) -> None:
        self.assertEqual(self.details(PT_I18N), [])

    def test_untranslated_title_and_purpose(self) -> None:
        copied = {**PT_I18N, "title": " sample ", "purpose": VALID_DESCRIPTOR["purpose"]}
        details = self.details(copied)
        self.assertEqual(len(details), 2, details)
        self.assertTrue(all("same as the English" in d for d in details))

    def test_missing_field(self) -> None:
        self.assertEqual(len(self.details({"title": "Amostra"})), 2)


class TestCommandLine(BlockCase):
    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--blocks-dir", str(self.root), *args])
        return code, out.getvalue()

    def test_text_report_of_a_clean_tree(self) -> None:
        make_valid_block(self.root)
        code, text = self.run_main()
        self.assertEqual((code, text.strip()), (0, "1 blocks x 16 rules, 0 violations"))

    def test_text_report_has_one_located_line_per_violation(self) -> None:
        make_valid_block(self.root, files={"sample/domain/model.py": "X = 1\nimport requests\n"})
        code, text = self.run_main()
        lines = text.strip().splitlines()
        self.assertEqual(code, 1)
        self.assertEqual(lines[-1], "1 blocks x 16 rules, 1 violations")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("sample R06 sample/domain/model.py:2 "), lines[0])

    def test_json_report(self) -> None:
        make_valid_block(self.root, files={"sample/domain/model.py": "import requests\n"})
        code, text = self.run_main("--json")
        payload = json.loads(text)
        self.assertEqual(code, 1)
        self.assertEqual(payload["blocks"], ["sample"])
        self.assertEqual(payload["rules"], [f"R{n:02d}" for n in range(1, 17)])
        self.assertEqual((payload["block_count"], payload["rule_count"], payload["violation_count"]), (1, 16, 1))
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["violations"][0]["line"], 1)

    def test_zero_blocks_is_a_failure(self) -> None:
        for args in ((), ("--json",)):
            with self.subTest(args=args):
                code, text = self.run_main(*args)
                self.assertNotEqual(code, 0)
                self.assertIn("no blocks found", text)
        code, _ = main_quiet(["--blocks-dir", str(self.root / "missing")])
        self.assertNotEqual(code, 0)


def main_quiet(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        return main(argv), out.getvalue()


BROKEN_BLOCKS = {
    "R01": {"files": {"SPEC.md": ""}},
    "R02": {"descriptor": {"status": "bogus"}},
    "R03": {"descriptor": {"name": "other"}},
    "R04": {"descriptor": {"version": "9.9.9"}},
    "R05": {"files": {"contracts/undeclared.json": "{}"}},
    "R06": {"files": {"sample/domain/model.py": "import requests\n"}},
    "R07": {"files": TERRAFORM_FILES, "descriptor": {"portability": {**PORTABILITY_EXCEPTION, "exception": {"provider": "x"}}}},
    "R08": {"descriptor": {"failure_modes": {"modes": ["x"], "isolation": "x", "consumer_action": "x"}}},
    "R09": {"files": {"docs/two words.md": "text\n"}},
    "R10": {"descriptor": {"uses": ["ghost"]}},
    "R11": {"files": {"sample/domain/model.py": "from sample.adapters import outbound\n"}},
    "R12": {"files": {"README.pt-BR.md": "# Amostra\n"}},
    "R13": {"files": {"examples/minimal.config.json": '{"port": "high"}'}},
    "R14": {"files": {**TERRAFORM_FILES, "terraform/variables.tf": "# nothing\n"}},
    "R15": {"files": {"sample/domain/model.py": 'X = "n\u00e3o"\n'}},
    "R16": {"descriptor": {"i18n": {"pt-BR": {**PT_I18N, "title": "Sample"}}}},
}


class TestEveryRuleHasAFailingFixture(BlockCase):
    def test_there_are_sixteen_rules_named_in_order(self) -> None:
        self.assertEqual(len(rules.RULES), 16)
        self.assertEqual([rules.rule_id(rule) for rule in rules.RULES], [f"R{n:02d}" for n in range(1, 17)])

    def test_valid_fixture_passes_every_rule(self) -> None:
        make_valid_block(self.root)
        self.assertEqual(rules.verify_all(self.root), [])

    def test_each_rule_function_rejects_its_broken_fixture(self) -> None:
        self.assertEqual(sorted(BROKEN_BLOCKS), [rules.rule_id(rule) for rule in rules.RULES])
        for rule in rules.RULES:
            with self.subTest(rule=rule.__name__), tempfile.TemporaryDirectory() as tmp:
                block_dir = make_valid_block(Path(tmp), **BROKEN_BLOCKS[rules.rule_id(rule)])
                found = rule(block_dir, rules.load_block_schema(Path(tmp)), {"sample"})
                self.assertTrue(found, "broken fixture was accepted")
                self.assertEqual({v.rule for v in found}, {rules.rule_id(rule)})

    def test_each_broken_fixture_fails_the_whole_run(self) -> None:
        for rule, broken in BROKEN_BLOCKS.items():
            with self.subTest(rule=rule), tempfile.TemporaryDirectory() as tmp:
                make_valid_block(Path(tmp), **broken)
                self.assertIn(rule, {v.rule for v in rules.verify_all(Path(tmp))})

    def test_a_rule_that_always_passes_would_be_caught(self) -> None:
        """Mutation check: silencing any single rule makes its broken fixture pass the whole run."""
        original = list(rules.RULES)
        self.addCleanup(rules.RULES.__setitem__, slice(None), original)
        for index, rule in enumerate(original):
            with self.subTest(rule=rule.__name__), tempfile.TemporaryDirectory() as tmp:
                rules.RULES[:] = original
                rules.RULES[index] = lambda *_: []
                make_valid_block(Path(tmp), **BROKEN_BLOCKS[rules.rule_id(rule)])
                self.assertNotIn(rules.rule_id(rule), {v.rule for v in rules.verify_all(Path(tmp))})


if __name__ == "__main__":
    unittest.main()
