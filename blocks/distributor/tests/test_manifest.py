"""Block manifest: catalog search keywords and the PT-BR texts."""

from __future__ import annotations

import json
import pathlib
import unittest

MANIFEST = pathlib.Path(__file__).resolve().parents[1] / "block.json"


class TestManifest(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = MANIFEST.read_text(encoding="utf-8")
        self.manifest = json.loads(self.raw)
        self.pt = self.manifest["i18n"]["pt-BR"]

    def test_queue_keywords_find_the_block_in_both_languages(self) -> None:
        self.assertIn("queue", self.manifest["keywords"])
        self.assertIn("fila", self.pt["keywords"])

    def test_portuguese_texts_are_written_with_accents_and_without_escapes(self) -> None:
        self.assertNotIn("\\u", self.raw)
        self.assertIn("Lê eventos", self.pt["purpose"])
        self.assertIn("tópicos", self.pt["purpose"])
        self.assertIn("domínio", self.pt["when_to_use"])
        self.assertIn("comunicação", self.pt["when_not_to_use"])
        for keyword in ("distribuição", "projeção", "contábil", "analítico", "vários tópicos"):
            self.assertIn(keyword, self.pt["keywords"])

    def test_failure_modes_name_the_unavailable_health_status(self) -> None:
        self.assertTrue(any("503" in mode for mode in self.manifest["failure_modes"]["modes"]))


if __name__ == "__main__":
    unittest.main()
