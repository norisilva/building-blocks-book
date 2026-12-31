"""Documentation checks: PT-BR is real Portuguese, EN and PT-BR have the same
structure, and the operational behaviour a consumer depends on is written down."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from catalog.adapters.inbound import http_server
from catalog.domain.search import normalize_text

BLOCK_DIR = Path(__file__).resolve().parents[1]

PT_BR_HEADINGS = (
    "## Propósito e Fronteira",
    "## Golden Path",
    "## Níveis de Personalização",
    "## Modos de Falha",
)

# Portuguese words written without their accents. None of them is a valid word.
UNACCENTED = re.compile(
    r"\b(proposito|nao|expoe|bilingue|ingles|portugues|configuracao|codigo|catalogo|"
    r"servicos?|validos?|invalidos?|producao|niveis|nivel|personalizacao|especificacao|"
    r"execucao|critico|raizes|multiplas|basico|avancado|intermediario|sao|descricao|"
    r"indexacao|obrigatoria|recuperacao|prontidao|parametros?|metodos?|"
    r"versao|versoes|resposta invalida|requisicao|requisicoes|notificacoes|extensoes|"
    r"saida|inicializacao|migracao|padrao|padroes|unico|unica|tambem|ate|so)\b",
    re.IGNORECASE,
)

BEHAVIOUR_TOKENS = (
    "`query`",
    "`shape`",
    "`locale`",
    "HEAD",
    "400",
    "405",
    "422",
    "503",
    "`Allow: GET, HEAD`",
    "application/problem+json",
    "`id: null`",
    "`extensions`",
    "`jsonrpc`",
    "CATALOG_CONFIG",
    "CATALOG_ROOTS",
    "CATALOG_HOST",
    "CATALOG_PORT",
)


def read(name: str) -> str:
    return (BLOCK_DIR / name).read_text(encoding="utf-8")


def prose(text: str) -> str:
    """Text without fenced blocks, inline code and link targets."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", " ", text)
    return re.sub(r"\]\([^)]*\)", "]", text)


def structure(text: str) -> tuple[list[int], int, int]:
    outside = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    levels = [len(m.group(1)) for m in re.finditer(r"^(#+) ", outside, flags=re.MULTILINE)]
    fences = text.count("```") // 2
    bullets = len(re.findall(r"^- ", outside, flags=re.MULTILINE))
    return levels, fences, bullets


class TestPortugueseDocs(unittest.TestCase):
    def test_readme_has_the_accented_headings(self):
        text = read("README.pt-BR.md")
        for heading in PT_BR_HEADINGS:
            self.assertIn(heading, text)

    def test_no_word_is_missing_its_accent(self):
        for name in ("README.pt-BR.md", "SPEC.pt-BR.md"):
            found = sorted({m.group(0).lower() for m in UNACCENTED.finditer(prose(read(name)))})
            self.assertEqual(found, [], f"{name} has unaccented words")

    def test_language_switch_label(self):
        for name in ("README.md", "README.pt-BR.md", "SPEC.md", "SPEC.pt-BR.md"):
            self.assertIn("Português (BR)", read(name), name)


class TestParity(unittest.TestCase):
    def test_english_and_portuguese_have_the_same_structure(self):
        for english, portuguese in (("README.md", "README.pt-BR.md"), ("SPEC.md", "SPEC.pt-BR.md")):
            self.assertEqual(structure(read(english)), structure(read(portuguese)), english)

    def test_code_blocks_are_identical(self):
        def blocks(name):
            return re.findall(r"```.*?```", read(name), flags=re.DOTALL)

        self.assertEqual(blocks("README.md"), blocks("README.pt-BR.md"))

    def test_both_readmes_document_the_behaviour_consumers_depend_on(self):
        for name in ("README.md", "README.pt-BR.md"):
            text = read(name)
            for token in BEHAVIOUR_TOKENS:
                self.assertIn(token, text, f"{name} does not mention {token}")
            self.assertRegex(text, r"\b2\b.*`roots`|`roots`.*\b2\b", name)

    def test_readmes_name_the_query_parameters_each_route_accepts(self):
        accepted = {
            "search": sorted(http_server.SEARCH_PARAMETERS),
            "health": sorted(http_server.NO_PARAMETERS),
            "others": sorted(http_server.LOCALE_ONLY),
        }
        self.assertEqual(accepted, {"search": ["locale", "query", "shape"], "health": [], "others": ["locale"]})
        for name in ("README.md", "README.pt-BR.md"):
            rule = next(line for line in read(name).splitlines() if line.startswith("- `/v1/blocks`"))
            search, health, others = rule.split(". ")[:3]
            self.assertEqual(sorted(re.findall(r"`([a-z]+)`", search)), accepted["search"], name)
            self.assertEqual(re.findall(r"`([^`]+)`", health), ["/health"], name)
            self.assertEqual(re.findall(r"`([^`]+)`", others), ["locale"], name)
        self.assertIn("`/health` accepts no parameter.", read("README.md"))
        self.assertIn("`/health` não aceita parâmetro.", read("README.pt-BR.md"))

    def test_inline_code_spans_are_the_same_in_both_readmes(self):
        def spans(name):
            return sorted(re.findall(r"`[^`\n]+`", re.sub(r"```.*?```", "", read(name), flags=re.DOTALL)))

        self.assertEqual(spans("README.md"), spans("README.pt-BR.md"))

    def test_both_specs_state_the_limits(self):
        for name in ("SPEC.md", "SPEC.pt-BR.md"):
            text = read(name)
            self.assertEqual(text.count("\n## "), 4, name)
            for token in ("`//health`", "`rejected`", "stdio", "422"):
                self.assertIn(token, text, f"{name} does not mention {token}")

    def test_changelog_records_the_breaking_changes(self):
        text = read("CHANGELOG.md")
        self.assertIn("## 2.0.0", text)
        for token in ("`q`", "422", "405", "`optional_dependencies`", "`id: null`"):
            self.assertIn(token, text)


class TestDescriptorI18n(unittest.TestCase):
    def setUp(self):
        self.raw = read("block.json")
        self.descriptor = json.loads(self.raw)
        self.pt = self.descriptor["i18n"]["pt-BR"]

    def test_json_is_utf8_without_escapes(self):
        self.assertNotIn("\\u", self.raw)

    def test_portuguese_values_are_accented_and_differ_from_english(self):
        self.assertEqual(self.pt["title"], "Catálogo")
        for field in ("title", "purpose", "when_to_use", "when_not_to_use"):
            self.assertNotEqual(self.pt[field], self.descriptor[field], field)
            self.assertFalse(self.pt[field].isascii(), field)
            self.assertEqual(UNACCENTED.findall(self.pt[field]), [], field)
        self.assertEqual(UNACCENTED.findall(" ".join(self.pt["keywords"])), [])

    def test_english_values_stay_ascii(self):
        english = {key: value for key, value in self.descriptor.items() if key != "i18n"}
        self.assertTrue(json.dumps(english, ensure_ascii=False).isascii())

    def test_search_ignores_accents_so_both_spellings_match(self):
        self.assertEqual(normalize_text("Catálogo"), normalize_text("catalogo"))
        self.assertIn("catalogo", [normalize_text(word) for word in self.pt["keywords"]])


if __name__ == "__main__":
    unittest.main()
