"""Documentation tests: bilingual parity, accents, documented knobs and operational limits."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from ingestion.config.loader import load_config
from tests.schema_validator import is_valid

BLOCK_ROOT = Path(__file__).resolve().parents[1]
PT_HEADINGS = ("Propósito e Fronteira", "Golden Path", "Níveis de Personalização", "Modos de Falha")
EN_HEADINGS = ("Purpose and Boundary", "Golden Path", "Customization Levels", "Failure Modes")


def read(name: str) -> str:
    return (BLOCK_ROOT / name).read_text(encoding="utf-8")


def headings(text: str) -> list[str]:
    return re.findall(r"^#{1,6} +(.+)$", text, flags=re.MULTILINE)


def fences(text: str) -> int:
    return len(re.findall(r"^```", text, flags=re.MULTILINE)) // 2


class TestBilingualDocs(unittest.TestCase):
    def test_readme_has_the_required_headings_in_both_languages(self) -> None:
        for name, required in (("README.md", EN_HEADINGS), ("README.pt-BR.md", PT_HEADINGS)):
            found = headings(read(name))
            for heading in required:
                self.assertTrue(any(heading in title for title in found), f"{name}: {heading}")

    def test_english_and_portuguese_have_the_same_structure(self) -> None:
        for english, portuguese in (("README.md", "README.pt-BR.md"), ("SPEC.md", "SPEC.pt-BR.md")):
            self.assertEqual(len(headings(read(english))), len(headings(read(portuguese))), english)
            self.assertEqual(fences(read(english)), fences(read(portuguese)), english)

    def test_portuguese_docs_are_accented_and_english_docs_link_the_right_label(self) -> None:
        for name in ("README.pt-BR.md", "SPEC.pt-BR.md"):
            text = read(name)
            for word in ("tópico", "não", "configuração", "idempotência"):
                self.assertIn(word, text.lower(), f"{name}: {word}")
            for bare in ("topico", "nao ", "configuracao", "idempotencia", "Especificacao"):
                self.assertNotIn(bare, text, f"{name}: {bare}")
        for name in ("README.md", "README.pt-BR.md", "SPEC.md", "SPEC.pt-BR.md"):
            self.assertIn("Português (BR)", read(name), name)

    def test_every_environment_variable_and_aws_knob_is_documented_in_both_readmes(self) -> None:
        block = json.loads(read("block.json"))
        knobs = block["configuration"]["environment_variables"] + [
            "transport.dlq_urls",
            "transport.queue_urls",
            "transport.topic_arns",
            "transport.local_emulator",
            "boto3",
            "contracts/health.openapi.json",
        ]
        for name in ("README.md", "README.pt-BR.md"):
            for knob in knobs:
                self.assertIn(knob, read(name), f"{name}: {knob}")

    def test_spec_states_the_operational_limits_in_both_languages(self) -> None:
        expectations = {
            "SPEC.md": ("at-least-once", "deterministic", "in memory", "restart", "redirect", "16 levels", "503"),
            "SPEC.pt-BR.md": ("pelo menos uma vez", "determinístico", "em memória", "reinício", "redirecionamento", "16 níveis", "503"),
        }
        for name, phrases in expectations.items():
            text = read(name)
            for phrase in phrases:
                self.assertIn(phrase, text, f"{name}: {phrase}")

    def test_spec_states_the_held_message_and_what_it_does_not_cover_in_both_languages(self) -> None:
        expectations = {
            "SPEC.md": ("holds one message", "without counting a delivery", "rest of the batch", "12 hours", "processes nothing else"),
            "SPEC.pt-BR.md": ("segura uma mensagem", "sem contar entrega", "restante do lote", "12 horas", "não processa mais nada"),
        }
        for name, phrases in expectations.items():
            text = read(name)
            for phrase in phrases:
                self.assertIn(phrase, text, f"{name}: {phrase}")
        self.assertNotIn("A slow destination spends deliveries", read("SPEC.md"))
        self.assertNotIn("Destino lento gasta entregas", read("SPEC.pt-BR.md"))

    def test_spec_bullets_match_in_both_languages(self) -> None:
        bullets = [len(re.findall(r"^- ", read(name), flags=re.MULTILINE)) for name in ("SPEC.md", "SPEC.pt-BR.md")]
        self.assertEqual(bullets[0], bullets[1])

    def test_destination_contract_and_block_metadata_describe_the_held_message(self) -> None:
        self.assertNotIn("the message returns to the queue and the worker pauses", read("contracts/destination.openapi.json"))
        self.assertIn("keeps the message", read("contracts/destination.openapi.json"))
        self.assertIn("holds the failed message", " ".join(json.loads(read("block.json"))["failure_modes"]["modes"]))
        self.assertIn("lease extension", read("CHANGELOG.md"))


class TestCatalogMetadata(unittest.TestCase):
    def setUp(self) -> None:
        self.block = json.loads(read("block.json"))

    def test_keywords_let_queue_and_fila_find_the_block(self) -> None:
        self.assertIn("queue", self.block["keywords"])
        self.assertIn("fila", self.block["i18n"]["pt-BR"]["keywords"])

    def test_portuguese_metadata_is_accented_and_stored_as_utf8(self) -> None:
        portuguese = self.block["i18n"]["pt-BR"]
        self.assertEqual(portuguese["title"], "Ingestão")
        self.assertIn("tópicos", portuguese["purpose"])
        self.assertIn("ingestão", portuguese["keywords"])
        self.assertNotIn("\\u", read("block.json"))

    def test_block_and_changelog_carry_no_fifo_or_bridge_leftovers(self) -> None:
        self.assertNotIn("FIFO", read("README.md") + read("README.pt-BR.md"))
        self.assertRegex(read("CHANGELOG.md"), r"(?m)^## 2\.0\.0")


class TestExamples(unittest.TestCase):
    def test_every_example_is_accepted_by_loader_and_schema(self) -> None:
        schema = json.loads(read("contracts/config.schema.json"))
        examples = sorted((BLOCK_ROOT / "examples").glob("*.json"))
        self.assertIn("aws.config.json", [path.name for path in examples])
        for path in examples:
            self.assertTrue(is_valid(json.loads(path.read_text(encoding="utf-8")), schema), path.name)
            load_config(path, {})

    def test_aws_example_wires_queue_dlq_and_topic_for_each_topic(self) -> None:
        cfg = load_config(BLOCK_ROOT / "examples/aws.config.json", {})
        transport = cfg["transport"]
        self.assertEqual(transport["backend"], "aws_sqs_sns")
        for inp in cfg["inputs"]:
            self.assertIn(inp["topic"], transport["queue_urls"])
            self.assertIn(inp["topic"], transport["dlq_urls"])
        self.assertIn(cfg["output"]["topic"], transport["topic_arns"])
        self.assertIs(transport["local_emulator"], False)


if __name__ == "__main__":
    unittest.main()
