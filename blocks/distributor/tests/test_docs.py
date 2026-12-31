"""Human docs: accents in PT-BR, EN/PT parity and the operational facts an operator needs."""

from __future__ import annotations

import json
import pathlib
import re
import unittest

BLOCK_DIR = pathlib.Path(__file__).resolve().parents[1]
UNACCENTED = re.compile(
    r"\b(proposito|topicos?|nao|producao|configuracao|personalizacao|niveis|especificacao|recuperacao|"
    r"politica|dominio|memoria|prontidao|portugues|unico|estaticos?|dinamicos?|basico)\b",
    re.IGNORECASE,
)


def read(name: str) -> str:
    return (BLOCK_DIR / name).read_text(encoding="utf-8")


def headings(text: str) -> list[str]:
    return [line.lstrip("#").strip() for line in text.splitlines() if line.startswith("#")]


def fences(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.startswith("```"))


class TestPortugueseDocs(unittest.TestCase):
    def test_readme_has_the_accented_headings_the_verifier_requires(self) -> None:
        found = headings(read("README.pt-BR.md"))
        for required in ("Propósito e Fronteira", "Golden Path", "Níveis de Personalização", "Modos de Falha"):
            self.assertTrue(any(required in heading for heading in found), required)

    def test_portuguese_docs_are_written_with_accents(self) -> None:
        for name in ("README.pt-BR.md", "SPEC.pt-BR.md"):
            prose = re.sub(r"`[^`]*`|\]\([^)]*\)", "", read(name))
            self.assertEqual(UNACCENTED.findall(prose), [], name)

    def test_language_switch_uses_the_accented_label(self) -> None:
        for name in ("README.md", "README.pt-BR.md", "SPEC.md", "SPEC.pt-BR.md"):
            self.assertIn("Português (BR)", read(name), name)

    def test_english_and_portuguese_have_the_same_structure(self) -> None:
        for english, portuguese in (("README.md", "README.pt-BR.md"), ("SPEC.md", "SPEC.pt-BR.md")):
            self.assertEqual(len(headings(read(english))), len(headings(read(portuguese))), english)
            self.assertEqual(fences(read(english)), fences(read(portuguese)), english)


class TestOperationalDocs(unittest.TestCase):
    def test_readmes_document_every_environment_variable(self) -> None:
        manifest = json.loads(read("block.json"))
        for name in ("README.md", "README.pt-BR.md"):
            for variable in manifest["configuration"]["environment_variables"]:
                self.assertIn(f"`{variable}`", read(name), f"{variable} in {name}")

    def test_readmes_document_the_aws_settings_and_the_health_statuses(self) -> None:
        for name in ("README.md", "README.pt-BR.md"):
            text = read(name)
            for term in ("local_emulator", "transport.dlq_urls", "transport.queue_urls", "503", "`unavailable`",
                         "`degraded`", "contracts/health.openapi.json", "boto3"):
                self.assertIn(term, text, f"{term} in {name}")

    def test_readmes_document_the_terraform_inputs_and_outputs(self) -> None:
        for name in ("README.md", "README.pt-BR.md"):
            text = read(name)
            for term in ("dead_letter_target_arn", "create_dlq", "alarm_actions", "runtime_topic_names",
                         "block_transport_config", "kms_master_key_id", "name_prefix"):
                self.assertIn(f"`{term}`", text, f"{term} in {name}")

    def test_specs_state_the_operational_limits(self) -> None:
        english = read("SPEC.md")
        for phrase in ("Operational Limits", "at-least-once", "deterministic", "in memory", "spends deliveries",
                       "262144"):
            self.assertIn(phrase, english, phrase)
        portuguese = read("SPEC.pt-BR.md")
        for phrase in ("Limites Operacionais", "pelo menos uma vez", "determinístico", "em memória",
                       "gasta entregas", "262144"):
            self.assertIn(phrase, portuguese, phrase)

    def test_specs_state_the_partial_fan_out_and_the_idle_pause(self) -> None:
        english = read("SPEC.md")
        for phrase in ("at-least-once per target", "not atomic", "redrive", "`MessageTooLong`", "0.1 seconds"):
            self.assertIn(phrase, english, phrase)
        portuguese = read("SPEC.pt-BR.md")
        for phrase in ("pelo menos uma vez por destino", "não é atômica", "reenvio", "`MessageTooLong`",
                       "0,1 segundo"):
            self.assertIn(phrase, portuguese, phrase)

    def test_changelog_has_the_manifest_version_and_this_round(self) -> None:
        changelog = read("CHANGELOG.md")
        version = json.loads(read("block.json"))["version"]
        self.assertRegex(changelog, rf"(?m)^## \[?v?{re.escape(version)}\b")
        for term in ("503", "dlq_urls", "local_emulator", "PermanentTransportError"):
            self.assertIn(term, changelog, term)


if __name__ == "__main__":
    unittest.main()
