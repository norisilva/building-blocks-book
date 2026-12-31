"""Checks that the documents carry no personal data and no tool attribution."""
import re
import unittest

from tests import prose

_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_ATTRIBUTION = re.compile(r"co-authored-by|generated (?:with|by)|written by an? (?:ai|assistant)", re.IGNORECASE)
_EXTERNAL_LINK = re.compile(r"https?://([^/\s)\"'>]+)")
_PLACEHOLDER_DOMAINS = {"example.com", "example.org", "example.net"}
_AUTHOR_HOSTS = {"norisilva.github.io"}
_ALLOWED_HOSTS = {"json-schema.org", "localhost", "127.0.0.1"} | _AUTHOR_HOSTS


def published_documents():
    documents = prose.english_documents() + prose.portuguese_documents()
    documents.append(prose.REPO_ROOT / "CLAUDE.md")
    documents.extend(sorted(prose.DOCS_ROOT.rglob("*.json")))
    return documents


def host_of(authority):
    return authority.split("@")[-1].split(":")[0].lower()


class DiscretionTest(unittest.TestCase):
    def test_patterns_catch_what_they_guard_against(self):
        self.assertTrue(_ATTRIBUTION.search("Co-Authored-By: someone"))
        self.assertEqual(["corp.example.io"], _EMAIL.findall("mail jane@corp.example.io now"))
        self.assertEqual("intranet.corp", host_of(_EXTERNAL_LINK.findall("see https://intranet.corp:8443/x")[0]))

    def test_documents_carry_no_tool_attribution(self):
        for path in published_documents():
            with self.subTest(document=path.name):
                self.assertIsNone(_ATTRIBUTION.search(prose.read(path)))

    def test_email_addresses_use_placeholder_domains(self):
        for path in published_documents():
            with self.subTest(document=path.name):
                self.assertEqual(set(), set(_EMAIL.findall(prose.read(path))) - _PLACEHOLDER_DOMAINS)

    def test_external_links_point_only_to_open_specifications_and_the_author_page(self):
        for path in published_documents():
            hosts = {host_of(authority) for authority in _EXTERNAL_LINK.findall(prose.read(path))}
            with self.subTest(document=path.name):
                self.assertEqual(set(), hosts - _ALLOWED_HOSTS - _PLACEHOLDER_DOMAINS)


if __name__ == "__main__":
    unittest.main()
