"""The two READMEs describe the same tool and name what the code really exposes."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGLISH = (ROOT / "README.md").read_text(encoding="utf-8")
PORTUGUESE = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
CONTRACT = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
SOURCES = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "local_transport").glob("*.py"))


def _outline(text: str) -> list[int]:
    return [len(mark) for mark in re.findall(r"^(#{1,6}) ", text, flags=re.MULTILINE)]


def _code_literals(text: str) -> set[str]:
    return set(re.findall(r"`([^`\n]+)`", text))


class TestReadmeParity(unittest.TestCase):
    def test_both_languages_have_the_same_structure(self) -> None:
        self.assertEqual(_outline(ENGLISH), _outline(PORTUGUESE))
        self.assertGreater(len(_outline(ENGLISH)), 5)
        self.assertEqual(ENGLISH.count("```"), PORTUGUESE.count("```"))
        self.assertEqual(ENGLISH.count("\n|"), PORTUGUESE.count("\n|"))

    def test_both_languages_quote_the_same_code_literals(self) -> None:
        self.assertEqual(_code_literals(ENGLISH), _code_literals(PORTUGUESE))

    def test_portuguese_is_written_with_accents(self) -> None:
        for word in ("Português (BR)", "Início Rápido", "Variáveis de Ambiente", "padrão", "não"):
            self.assertIn(word, PORTUGUESE)
        for unaccented in ("Portugues", "Variaveis", "padrao", "Inicio", "Rapido"):
            self.assertNotRegex(PORTUGUESE, rf"\b{unaccented}\b")
        self.assertIn("Português (BR)", ENGLISH)


class TestReadmeMatchesTheCode(unittest.TestCase):
    def test_every_environment_variable_read_by_the_code_is_documented(self) -> None:
        variables = set(re.findall(r'environ\.get\("([A-Z_]+)"', SOURCES))
        self.assertEqual(variables, {"TRANSPORT_HOST", "TRANSPORT_PORT", "TRANSPORT_DATA"})
        self.assertLessEqual(variables, _code_literals(ENGLISH))

    def test_every_route_of_the_contract_is_documented(self) -> None:
        for path, item in CONTRACT["paths"].items():
            for method in item:
                if method in ("get", "put", "post", "delete"):
                    self.assertIn(f"{method.upper()} {path}", _code_literals(ENGLISH))

    def test_every_problem_code_raised_by_the_server_is_documented_with_its_status(self) -> None:
        raised = set(re.findall(r'ProblemError\(\s*(\d{3}), "([a-z-]+)"', SOURCES))
        self.assertGreaterEqual(len(raised), 8)
        for status, code in raised:
            self.assertRegex(ENGLISH, rf"\| `{code}` \| {status} \|")
            self.assertRegex(PORTUGUESE, rf"\| `{code}` \| {status} \|")

    def test_the_code_of_the_http_layer_errors_is_in_the_table_and_in_the_contract(self) -> None:
        self.assertIn('"invalid-request"', SOURCES)
        self.assertRegex(ENGLISH, r"\n\| `invalid-request` \| 400, 414, 431 or 505 \|")
        self.assertRegex(PORTUGUESE, r"\n\| `invalid-request` \| 400, 414, 431 ou 505 \|")
        self.assertIn("invalid-request", CONTRACT["info"]["description"])

    def test_the_contract_refuses_data_together_with_data_base64(self) -> None:
        event = CONTRACT["components"]["schemas"]["CloudEvent"]
        self.assertEqual(event["not"], {"required": ["data", "data_base64"]})
        self.assertEqual(event["properties"]["data_base64"]["contentEncoding"], "base64")

    def test_every_signal_that_stops_the_process_is_documented(self) -> None:
        for text in (ENGLISH, PORTUGUESE):
            for literal in ("`Ctrl+C`", "`SIGTERM`", "`Ctrl+Break`", "`SIGBREAK`"):
                self.assertIn(literal, text)

    def test_operational_limits_are_documented(self) -> None:
        for literal in ("262144", "10 s", "2 s", "[a-z0-9]{1,20}", "storage-unavailable"):
            self.assertIn(literal, ENGLISH)
            self.assertIn(literal, PORTUGUESE)


if __name__ == "__main__":
    unittest.main()
