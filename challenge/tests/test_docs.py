"""Checks that the challenge documents are bilingual, equivalent and match the harness."""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHALLENGE_ROOT / "acceptance"))

import expectation  # noqa: E402

DOCUMENTS = ("README", "RULES", "AGENT-PROMPT")
LANGUAGE_SWITCH = "[English]({name}.md) | [Português (BR)]({name}.pt-BR.md)"
UNACCENTED_PORTUGUESE = re.compile(
    r"\b(nao|voce|funcao|decisao|analise|codigo|topicos?|catalogo|solucao|referencia|"
    r"configuracao|repositorio|comunicacao|ingestao|deduplicacao|distribuicao|versao|"
    r"condicao|analitico|unica|proprio|disponiveis|saida|tres|portugues|"
    r"vao|estao|sao|serao|entao|tambem|ja|ate|so|sera|apos|atraves|alem|"
    r"possivel|necessario|numero|maximo|minimo|ultim[oa]s?|proxim[oa]s?)\b",
    re.IGNORECASE,
)
FENCE = re.compile(r"^```", re.MULTILINE)
HEADING = re.compile(r"^(#+) ", re.MULTILINE)
TABLE_ROW = re.compile(r"^\|", re.MULTILINE)


def _read(name: str, portuguese: bool = False) -> str:
    suffix = ".pt-BR.md" if portuguese else ".md"
    return (CHALLENGE_ROOT / f"{name}{suffix}").read_text(encoding="utf-8")


def _prose(text: str) -> str:
    """Text outside fenced code blocks and inline code, where Portuguese must be accented."""
    without_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    without_links = re.sub(r"\]\([^)]*\)", "]", without_fences)
    return re.sub(r"`[^`]*`", "", without_links)


def _prompt_block(text: str) -> str:
    return re.search(r"```text\n(.*?)```", text, flags=re.DOTALL).group(1)


class TestBilingualParity(unittest.TestCase):
    def test_both_languages_have_the_same_structure(self) -> None:
        for name in DOCUMENTS:
            english, portuguese = _read(name), _read(name, portuguese=True)
            for label, pattern in (("headings", HEADING), ("fences", FENCE), ("table rows", TABLE_ROW)):
                with self.subTest(document=name, element=label):
                    self.assertEqual(pattern.findall(english), pattern.findall(portuguese))

    def test_commands_and_json_are_identical_in_both_languages(self) -> None:
        blocks = re.compile(r"```(?:bash|json)\n.*?```", re.DOTALL)
        for name in DOCUMENTS:
            with self.subTest(document=name):
                self.assertEqual(blocks.findall(_read(name)), blocks.findall(_read(name, portuguese=True)))

    def test_language_switch_uses_the_accented_label(self) -> None:
        for name in DOCUMENTS:
            for portuguese in (False, True):
                with self.subTest(document=name, portuguese=portuguese):
                    self.assertIn(LANGUAGE_SWITCH.format(name=name), _read(name, portuguese))

    def test_portuguese_prose_is_accented(self) -> None:
        for name in DOCUMENTS:
            with self.subTest(document=name):
                text = _read(name, portuguese=True)
                prose = _prose(text.replace(_prompt_block(text), "")) if name == "AGENT-PROMPT" else _prose(text)
                self.assertEqual(UNACCENTED_PORTUGUESE.findall(prose), [])
                self.assertRegex(prose, "[ãçéíóú]")

    def test_portuguese_agent_prompt_is_accented(self) -> None:
        prompt = _prompt_block(_read("AGENT-PROMPT", portuguese=True))
        self.assertEqual(UNACCENTED_PORTUGUESE.findall(re.sub(r"\S*/\S*", "", prompt)), [])


class TestAgentPrompt(unittest.TestCase):
    def test_mcp_configuration_is_valid_json(self) -> None:
        for portuguese in (False, True):
            with self.subTest(portuguese=portuguese):
                block = re.search(r"```json\n(.*?)```", _read("AGENT-PROMPT", portuguese), flags=re.DOTALL).group(1)
                self.assertIn("catalog", json.loads(block)["mcpServers"])

    def test_locale_is_asked_only_for_the_tools_that_translate(self) -> None:
        prompt = _prompt_block(_read("AGENT-PROMPT", portuguese=True))
        step = next(line for line in prompt.splitlines() if "pt-BR" in line and "locale" in line)
        localized, _, rest = step.partition("locale")
        self.assertIn("search_blocks", localized)
        self.assertIn("describe_block", localized)
        self.assertNotIn("get_contract", localized)
        self.assertIn("get_contract", rest)

    def test_both_prompts_have_the_same_numbered_steps(self) -> None:
        steps = re.compile(r"^\d\. ", re.MULTILINE)
        english = steps.findall(_prompt_block(_read("AGENT-PROMPT")))
        portuguese = steps.findall(_prompt_block(_read("AGENT-PROMPT", portuguese=True)))
        self.assertEqual(english, portuguese)
        self.assertEqual(len(english), 5)


class TestReadmeMatchesTheHarness(unittest.TestCase):
    def setUp(self) -> None:
        events = expectation.load_samples(CHALLENGE_ROOT / "samples")
        for topic, hidden in expectation.hidden_events().items():
            events.setdefault(topic, []).extend(hidden)
        self.expected = expectation.build_expectation(events)

    def test_readme_quotes_the_computed_totals(self) -> None:
        dead = sum(len(ids) for ids in self.expected.dead_letters.values())
        totals = (
            f"{self.expected.received} in, {len(self.expected.analytics)} decided, "
            f"{len(self.expected.accounting)} accounting, {len(self.expected.analytics)} analytics, "
            f"{len(self.expected.dispatches)} dispatches, {dead} DLQ"
        )
        for portuguese in (False, True):
            with self.subTest(portuguese=portuguese):
                self.assertIn(totals, _read("README", portuguese))

    def test_readme_tells_how_to_repeat_the_drawn_amounts(self) -> None:
        for portuguese in (False, True):
            with self.subTest(portuguese=portuguese):
                text = _read("README", portuguese)
                self.assertIn("`--seed`", text)
                self.assertIn("`CHALLENGE_PROBE_SEED`", text)

    def test_readme_tells_about_the_hidden_boundary_orders(self) -> None:
        self.assertIn("hidden boundary orders", _read("README"))
        self.assertIn("pedidos de fronteira ocultos", _read("README", portuguese=True))

    def test_readme_documents_the_timing_assumptions(self) -> None:
        ingestion = json.loads((CHALLENGE_ROOT / "skeleton/config/ingestion.json").read_text(encoding="utf-8"))
        destination_timeout = ingestion["destination"]["timeout_seconds"]
        visibility = ingestion["transport"]["visibility_timeout_seconds"]
        deliveries = ingestion["transport"]["max_deliveries"]
        for portuguese, heading in ((False, "## Timing Assumptions"), (True, "## Premissas de Tempo")):
            with self.subTest(portuguese=portuguese):
                text = _read("README", portuguese)
                self.assertIn(heading, text)
                section = text.split(heading, 1)[1].split("\n## ", 1)[0]
                self.assertIn(f"`{destination_timeout}` s", section)
                self.assertIn(f"`{visibility}` s", section)
                self.assertIn(f"`{deliveries}`", section)
                self.assertIn("`20` s", section)
                self.assertRegex(section, "concurren|concorr")


if __name__ == "__main__":
    unittest.main()
