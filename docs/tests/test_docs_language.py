"""Language, accent and EN/PT-BR parity checks for the human documentation."""
import re
import unittest

from tests import prose

LANGUAGE_LABEL = "Português (BR)"

# ASCII spellings of Portuguese words that are only correct with diacritics.
UNACCENTED_WORDS = frozenset(
    """
    alem analitico analiticos apos ate atraves bilingue bilingues canonicos catalogo cenarios
    cobranca codigo comecam contabeis destinatario deterministicos diagnostico dinamico dinamicos
    diretorios dominio empirica especifico estaticos estrategia executaveis explicitos explicitas
    expoe extensivel heterogeneos indice industria ingles lancamentos logica mantem maquina
    maquinas memoria minima modulo modulos monoliticos mudancas multiplas nao negocio niveis nivel
    obrigatoria obrigatorio obrigatorios padrao personalizaveis plugaveis configuraveis politica
    politicas portavel portugues possuiam previsivel principio prontidao proposito proprio rapido
    repositorio reutilizavel saida saidas saudaveis saude semantica servicos testavel topico
    topicos tres unicas unico utilitaria variaveis versao visivel decisao decisoes inicio
    """.split()
)
UNACCENTED_SUFFIXES = re.compile(r"^\w+(?:cao|coes|sao|soes|encia|encias|ancia|ancias)$")
_WORD = re.compile(r"[A-Za-zÀ-ÿ]+")


def unaccented_words_in(text):
    words = {word.lower() for word in _WORD.findall(prose.prose_of(text))}
    return sorted(
        word for word in words if word in UNACCENTED_WORDS or UNACCENTED_SUFFIXES.match(word)
    )


class PortugueseAccentsTest(unittest.TestCase):
    def test_detector_flags_unaccented_and_accepts_accented_words(self):
        self.assertEqual(
            ["configuracao", "nao", "resiliencia"],
            unaccented_words_in("A configuracao nao cobre resiliencia"),
        )
        self.assertEqual([], unaccented_words_in("A configuração não cobre resiliência"))

    def test_detector_ignores_code_and_link_targets(self):
        text = "Use `modulo` em [guia](docs/modulo.md)\n```bash\nnao\n```\n"
        self.assertEqual([], unaccented_words_in(text))

    def test_portuguese_documents_use_diacritics(self):
        for path in prose.portuguese_documents():
            with self.subTest(document=path.name):
                self.assertEqual([], unaccented_words_in(prose.read(path)))


class LanguageSwitchTest(unittest.TestCase):
    def test_every_document_offers_the_accented_language_label(self):
        for path in prose.english_documents() + prose.portuguese_documents():
            with self.subTest(document=str(path.relative_to(prose.REPO_ROOT))):
                text = prose.read(path)
                self.assertIn(LANGUAGE_LABEL, text)
                self.assertNotIn("Portugues BR", text)


class BilingualParityTest(unittest.TestCase):
    def test_both_languages_have_the_same_documents(self):
        english = {p.relative_to(prose.DOCS_ROOT / "en") for p in (prose.DOCS_ROOT / "en").rglob("*.md")}
        portuguese = {
            p.relative_to(prose.DOCS_ROOT / "pt-br") for p in (prose.DOCS_ROOT / "pt-br").rglob("*.md")
        }
        self.assertEqual(english, portuguese)

    def test_counterparts_have_the_same_structure(self):
        pairs = [
            (path, prose.DOCS_ROOT / "pt-br" / path.relative_to(prose.DOCS_ROOT / "en"))
            for path in sorted((prose.DOCS_ROOT / "en").rglob("*.md"))
        ]
        pairs.extend((prose.REPO_ROOT / en, prose.REPO_ROOT / pt) for en, pt in prose.ROOT_PAIRS)
        for english, portuguese in pairs:
            with self.subTest(document=english.name):
                english_text, portuguese_text = prose.read(english), prose.read(portuguese)
                self.assertEqual(
                    [h.split(" ")[0] for h in prose.headings_of(english_text)],
                    [h.split(" ")[0] for h in prose.headings_of(portuguese_text)],
                )
                self.assertEqual(prose.fence_count(english_text), prose.fence_count(portuguese_text))


class LicenseTest(unittest.TestCase):
    def test_mit_license_ships_at_the_repository_root(self):
        license_file = prose.REPO_ROOT / "LICENSE"
        self.assertTrue(license_file.is_file(), "LICENSE is missing at the repository root")
        self.assertIn("MIT License", prose.read(license_file))

    def test_both_root_readmes_link_the_license(self):
        for name in ("README.md", "README.pt-BR.md"):
            with self.subTest(document=name):
                self.assertIn("](LICENSE)", prose.read(prose.REPO_ROOT / name))


if __name__ == "__main__":
    unittest.main()
