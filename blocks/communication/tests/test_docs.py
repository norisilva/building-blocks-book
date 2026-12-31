"""Documentation tests: bilingual parity, accented PT-BR, and the operational facts a consumer needs."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

BLOCK_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
DOCUMENTED_SETTINGS = (
    "transport.dlq_urls",
    "transport.local_emulator",
    "allow_external_templates_dir",
    "on_no_subscriber",
    "contracts/health.openapi.json",
    "dead_letter_target_arn",
    "262144",
)


def read(name: str) -> str:
    return (BLOCK_ROOT / name).read_text(encoding="utf-8")


def structure(text: str) -> tuple[int, int, int]:
    lines = text.splitlines()
    headings = sum(1 for line in lines if re.match(r"#{1,6} ", line))
    fences = sum(1 for line in lines if line.startswith("```"))
    bullets = sum(1 for line in lines if line.startswith("- "))
    return headings, fences, bullets


class TestBilingualDocs(unittest.TestCase):
    def test_english_and_portuguese_have_the_same_structure(self) -> None:
        for english, portuguese in (("README.md", "README.pt-BR.md"), ("SPEC.md", "SPEC.pt-BR.md")):
            self.assertEqual(structure(read(english)), structure(read(portuguese)), english)

    def test_portuguese_readme_has_the_accented_required_headings(self) -> None:
        text = read("README.pt-BR.md")
        for heading in ("Propósito e Fronteira", "Golden Path", "Níveis de Personalização", "Modos de Falha"):
            self.assertRegex(text, rf"(?m)^## .*{heading}")

    def test_portuguese_docs_are_accented(self) -> None:
        for name in ("README.pt-BR.md", "SPEC.pt-BR.md"):
            text = read(name)
            for unaccented in ("Proposito", "Especificacao", "configuracao", "producao", " nao ", "dominio", "versao"):
                self.assertNotIn(unaccented, text, name)

    def test_language_switch_uses_the_agreed_label(self) -> None:
        for name in ("README.md", "README.pt-BR.md", "SPEC.md", "SPEC.pt-BR.md"):
            self.assertIn("[Português (BR)]", read(name), name)

    def test_both_readmes_list_every_environment_variable_and_new_setting(self) -> None:
        expected = [*MANIFEST["configuration"]["environment_variables"], *DOCUMENTED_SETTINGS]
        for name in ("README.md", "README.pt-BR.md"):
            text = read(name)
            for item in expected:
                self.assertIn(item, text, f"{name} does not mention {item}")

    def test_both_readmes_link_every_declared_contract(self) -> None:
        for name in ("README.md", "README.pt-BR.md"):
            for contract in MANIFEST["contracts"]:
                self.assertIn(f"]({contract['path']})", read(name))

    def test_specs_state_the_operational_limits(self) -> None:
        english, portuguese = read("SPEC.md"), read("SPEC.pt-BR.md")
        for fact in ("at least once", "deduplicate", "in memory", "restart during a pause", "depth of 16", "4096"):
            self.assertIn(fact, english)
        for fact in ("pelo menos uma vez", "deduplicar", "em memória", "reinício durante uma pausa", "16 níveis", "4096"):
            self.assertIn(fact, portuguese)


class TestManifestTranslation(unittest.TestCase):
    def test_search_keywords_cover_queue_in_both_languages(self) -> None:
        self.assertIn("queue", MANIFEST["keywords"])
        self.assertIn("fila", MANIFEST["i18n"]["pt-BR"]["keywords"])

    def test_portuguese_values_are_accented_and_differ_from_english(self) -> None:
        translated = MANIFEST["i18n"]["pt-BR"]
        self.assertEqual(translated["title"], "Comunicação")
        self.assertIn("domínio", translated["purpose"])
        self.assertIn("notificação", translated["keywords"])
        self.assertNotEqual(translated["purpose"], MANIFEST["purpose"])

    def test_manifest_is_stored_as_utf8_without_escapes(self) -> None:
        self.assertNotIn("\\u", read("block.json"))


if __name__ == "__main__":
    unittest.main()
