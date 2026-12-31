"""Human documentation stays bilingual, accented and in step with the runtime."""

import json
import re
import unittest
from pathlib import Path

from idempotency.adapters.inbound.http_server import PROBLEMS

BLOCK_DIR = Path(__file__).resolve().parents[1]
DOC_PAIRS = (("README.md", "README.pt-BR.md"), ("SPEC.md", "SPEC.pt-BR.md"))
PT_BR_HEADINGS = ("Propósito e Fronteira", "Golden Path", "Níveis de Personalização", "Modos de Falha")
UNACCENTED_PT_BR = re.compile(
    r"\b(nao|ja|sao|esta|tambem|ate|apos|proposito|niveis|nivel|personalizacao|configuracao|retencao|producao|"
    r"especificacao|restricoes|operacao|operacoes|politica|politicas|basico|avancado|intermediario|"
    r"indisponivel|obrigatorio|memoria|reinicio|idempotencia|portugues|protecao|delecao|prontidao|"
    r"concluida|concluidas|temporarias|negocio|contabeis|cobrancas|lancamentos|plugavel|personalizaveis)\b",
    re.IGNORECASE,
)


def _read(name: str) -> str:
    return (BLOCK_DIR / name).read_text(encoding="utf-8")


def _outline(text: str) -> tuple[list[str], int]:
    headings, fences, in_fence = [], 0, False
    for line in text.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
            fences += in_fence
        elif not in_fence and line.startswith("#"):
            headings.append(line.lstrip("# ").strip())
    return headings, fences


def _prose(text: str) -> str:
    """Text without code fences, inline code and link targets, where ASCII words are expected."""
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", "", text)
    return re.sub(r"\]\([^)]*\)", "]", text)


class TestPortugueseDocsAreAccented(unittest.TestCase):
    def test_readme_has_the_accented_golden_path_headings(self):
        headings, _ = _outline(_read("README.pt-BR.md"))
        for expected in PT_BR_HEADINGS:
            self.assertTrue(any(expected in heading for heading in headings), expected)

    def test_portuguese_prose_has_no_unaccented_words(self):
        for _, portuguese in DOC_PAIRS:
            found = sorted({word.lower() for word in UNACCENTED_PT_BR.findall(_prose(_read(portuguese)))})
            self.assertEqual(found, [], portuguese)

    def test_language_switch_label_is_accented_in_every_doc(self):
        for pair in DOC_PAIRS:
            for name in pair:
                self.assertIn("[Português (BR)]", _read(name), name)

    def test_manifest_translation_is_accented_and_stored_as_utf8(self):
        raw = _read("block.json")
        translation = json.loads(raw)["i18n"]["pt-BR"]
        self.assertEqual(translation["title"], "Idempotência")
        self.assertEqual(UNACCENTED_PT_BR.findall(json.dumps(translation, ensure_ascii=False)), [])
        self.assertNotIn("\\u", raw)


class TestEnglishAndPortugueseAgree(unittest.TestCase):
    def test_same_number_of_headings_and_code_blocks(self):
        for english, portuguese in DOC_PAIRS:
            en_headings, en_fences = _outline(_read(english))
            pt_headings, pt_fences = _outline(_read(portuguese))
            self.assertEqual(len(en_headings), len(pt_headings), english)
            self.assertEqual(en_fences, pt_fences, english)

    def test_same_code_identifiers_are_mentioned(self):
        for english, portuguese in DOC_PAIRS:
            en_code = set(re.findall(r"`([^`\n]+)`", _read(english)))
            pt_code = set(re.findall(r"`([^`\n]+)`", _read(portuguese)))
            self.assertEqual(en_code ^ pt_code, set(), english)


class TestDocsFollowTheRuntime(unittest.TestCase):
    def test_every_environment_variable_is_documented_in_both_readmes(self):
        variables = json.loads(_read("block.json"))["configuration"]["environment_variables"]
        self.assertIn("AWS_REGION", variables)
        for name in ("README.md", "README.pt-BR.md"):
            text = _read(name)
            for variable in variables:
                self.assertIn(f"`{variable}`", text, f"{variable} missing in {name}")

    def test_every_problem_type_and_status_is_listed_in_both_specs(self):
        for name in ("SPEC.md", "SPEC.pt-BR.md"):
            text = _read(name)
            for problem_type, (status, _title) in PROBLEMS.items():
                self.assertRegex(text, rf"\| `{problem_type}` \| {status} \|", f"{problem_type} in {name}")

    def test_every_top_level_config_section_is_documented_in_both_readmes(self):
        schema = json.loads(_read("contracts/config.schema.json"))
        for name in ("README.md", "README.pt-BR.md"):
            text = _read(name)
            for section, definition in schema["properties"].items():
                for field in definition["properties"]:
                    self.assertIn(f"`{section}.{field}`", text, f"{section}.{field} missing in {name}")

    def test_operational_limits_are_stated_in_both_specs(self):
        for name, heading in (("SPEC.md", "Operational Limits"), ("SPEC.pt-BR.md", "Limites Operacionais")):
            headings, _ = _outline(_read(name))
            self.assertIn(heading, headings, name)

    def test_changelog_records_the_http_contract_changes(self):
        changelog = _read("CHANGELOG.md")
        for term in ("key-in-progress", "invalid-body", "405", "local_emulator", "boto3"):
            self.assertIn(term, changelog, term)


if __name__ == "__main__":
    unittest.main()
