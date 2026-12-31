"""Checks that every relative link of the human documentation resolves to a file of the repository."""
import re
import unittest

from tests import prose

_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")
_EXTERNAL = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def relative_targets_of(text):
    """Return the link targets found outside fenced blocks that point into the repository."""
    targets = []
    for target in _LINK.findall(prose._FENCE.sub("", text)):
        path = target.split("#", 1)[0]
        if path and not _EXTERNAL.match(path):
            targets.append(path)
    return targets


def broken_links_of(document):
    return sorted(
        target
        for target in relative_targets_of(prose.read(document))
        if not (document.parent / target).exists()
    )


class ExtractorTest(unittest.TestCase):
    def test_keeps_relative_targets_and_drops_external_anchor_and_fenced_ones(self):
        text = (
            "[a](../en/a.md) [b](https://example.com/x) [c](#section) [d](d.json#/properties)\n"
            "```bash\n[e](missing.md)\n```\n"
        )
        self.assertEqual(["../en/a.md", "d.json"], relative_targets_of(text))


class RelativeLinksTest(unittest.TestCase):
    def test_there_are_links_to_check(self):
        documents = prose.english_documents() + prose.portuguese_documents()
        self.assertGreater(sum(len(relative_targets_of(prose.read(path))) for path in documents), 20)

    def test_every_relative_link_resolves(self):
        for path in prose.english_documents() + prose.portuguese_documents():
            with self.subTest(document=str(path.relative_to(prose.REPO_ROOT))):
                self.assertEqual([], broken_links_of(path))

    def test_portuguese_events_contract_links_the_schemas_kept_in_english(self):
        document = prose.DOCS_ROOT / "pt-br" / "events-contract.md"
        schemas = [target for target in relative_targets_of(prose.read(document)) if target.endswith(".schema.json")]
        self.assertEqual(5, len(schemas))
        for target in schemas:
            with self.subTest(target=target):
                self.assertTrue(target.startswith("../en/events/"))
                self.assertTrue((document.parent / target).is_file())


if __name__ == "__main__":
    unittest.main()
