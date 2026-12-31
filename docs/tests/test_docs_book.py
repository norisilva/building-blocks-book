"""Checks that the root README presents the book and invites contributions."""
import unittest

from tests import prose

BOOK_TITLE = "Building Blocks com IA"
BOOK_SUBTITLE = "a estratégia que não começa do zero"
FORMER_TITLE = "Acelerando a Inovação"
COVER = "docs/assets/book-cover.jpg"
AUTHOR_PAGE = "https://norisilva.github.io"


class BookPresentationTest(unittest.TestCase):
    def test_root_readmes_present_the_book(self):
        for name in prose.ROOT_PAIRS[0]:
            text = prose.read(prose.REPO_ROOT / name)
            for fragment in (BOOK_TITLE, BOOK_SUBTITLE, "Nori Silva", COVER, AUTHOR_PAGE):
                with self.subTest(document=name, fragment=fragment):
                    self.assertIn(fragment, text)

    def test_cover_file_ships_with_the_repository(self):
        self.assertTrue((prose.REPO_ROOT / COVER).is_file())

    def test_no_document_uses_the_former_title(self):
        documents = prose.english_documents() + prose.portuguese_documents() + [prose.REPO_ROOT / "CLAUDE.md"]
        for path in documents:
            with self.subTest(document=path.name):
                self.assertNotIn(FORMER_TITLE, prose.read(path))

    def test_book_rights_are_kept_apart_from_the_code_license(self):
        expected = {"README.md": "all rights reserved", "README.pt-BR.md": "todos os direitos reservados"}
        for name, fragment in expected.items():
            with self.subTest(document=name):
                self.assertIn(fragment, prose.read(prose.REPO_ROOT / name))


class ContributionTest(unittest.TestCase):
    def test_each_root_readme_links_the_guide_in_its_language(self):
        for readme, guide in zip(*prose.ROOT_PAIRS):
            with self.subTest(document=readme):
                self.assertIn(f"]({guide})", prose.read(prose.REPO_ROOT / readme))


if __name__ == "__main__":
    unittest.main()
