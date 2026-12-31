"""Checks for the decision records and the documented operational limits."""
import unittest

from tests import prose

ADR_SECTIONS = {
    "en": ["## Status", "## Context", "## Decision", "## Consequences"],
    "pt-br": ["## Status", "## Contexto", "## Decisão", "## Consequências"],
}
OPERATIONAL_LIMITS = {
    "en": ("## Operational Limits", ["at-least-once", "in memory", "deliveries", "deduplicate"]),
    "pt-br": ("## Limites Operacionais", ["pelo menos uma vez", "em memória", "entregas", "deduplicar"]),
}


def adr_files(language):
    return sorted((prose.DOCS_ROOT / language / "adrs").glob("*.md"))


class DecisionRecordsTest(unittest.TestCase):
    def test_records_are_numbered_without_gaps_and_have_every_section(self):
        for language, sections in ADR_SECTIONS.items():
            files = adr_files(language)
            self.assertEqual(
                [f"{number:03d}" for number in range(1, len(files) + 1)],
                [path.name[:3] for path in files],
            )
            for path in files:
                with self.subTest(language=language, record=path.name):
                    self.assertEqual(sections, prose.headings_of(prose.read(path))[1:])

    def test_removed_transport_bridge_is_recorded(self):
        for language in ADR_SECTIONS:
            with self.subTest(language=language):
                record = prose.DOCS_ROOT / language / "adrs" / "006-transport-bridge-removal.md"
                self.assertTrue(record.is_file())
                self.assertIn("AwsSqsSnsTransport", prose.read(record))

    def test_typed_transport_errors_are_recorded(self):
        for language in ADR_SECTIONS:
            with self.subTest(language=language):
                record = prose.DOCS_ROOT / language / "adrs" / "007-typed-transport-errors.md"
                self.assertTrue(record.is_file())
                text = prose.read(record)
                for name in ("TransportError", "PermanentTransportError",
                             "TransportConfigurationError", "dlq_urls"):
                    self.assertIn(name, text)


class OperationalLimitsTest(unittest.TestCase):
    def test_architecture_documents_state_the_operational_limits(self):
        for language, (heading, terms) in OPERATIONAL_LIMITS.items():
            with self.subTest(language=language):
                text = prose.read(prose.DOCS_ROOT / language / "architecture.md")
                self.assertIn(heading, prose.headings_of(text))
                for term in terms:
                    self.assertIn(term, text)


if __name__ == "__main__":
    unittest.main()
