"""Numeric and inline-code parity between each EN document and its PT-BR counterpart."""
import re
import unittest
from collections import Counter

from tests import prose

_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_NUMBER = re.compile(
    r"(?<![\w.,])(\d+(?:[.,]\d+)*)(?:\s?(ms|s|min|h|%|x|kb|mb|gb|bytes?)(?![\w]))?",
    re.IGNORECASE,
)


def numbers_of(text):
    """Return the multiset of integers with 2+ digits and of numbers that carry a unit."""
    found = Counter()
    for value, unit in _NUMBER.findall(text):
        value = value.replace(",", ".")
        if unit:
            found[value + unit.lower()] += 1
        elif len(value) >= 2 and value.isdigit():
            found[value] += 1
    return found


def inline_code_of(text):
    """Return the set of inline-code spans found outside fenced blocks."""
    return {span.strip() for span in _INLINE_CODE.findall(prose._FENCE.sub("", text))}


def document_pairs():
    english_root, portuguese_root = prose.DOCS_ROOT / "en", prose.DOCS_ROOT / "pt-br"
    pairs = [
        (path, portuguese_root / path.relative_to(english_root))
        for path in sorted(english_root.rglob("*.md"))
    ]
    pairs.extend((prose.REPO_ROOT / en, prose.REPO_ROOT / pt) for en, pt in prose.ROOT_PAIRS)
    return pairs


def difference(english, portuguese):
    return {"only_en": sorted(english - portuguese), "only_pt_br": sorted(portuguese - english)}


class ExtractorTest(unittest.TestCase):
    def test_numbers_keep_long_integers_and_numbers_with_units(self):
        text = "Step 3 waits 5 s, retries 12 times within 1,5 s and caps at 70% of 256 KB."
        self.assertEqual(
            Counter({"5s": 1, "12": 1, "1.5s": 1, "70%": 1, "256kb": 1}), numbers_of(text)
        )

    def test_numbers_count_repetitions(self):
        self.assertEqual(Counter({"70": 2}), numbers_of("exit code 70 and again 70"))

    def test_inline_code_ignores_fenced_blocks(self):
        text = "Run `bb verify` and `mcp`.\n```bash\necho `date`\n```\n"
        self.assertEqual({"bb verify", "mcp"}, inline_code_of(text))


class TermParityTest(unittest.TestCase):
    def test_there_are_pairs_to_compare(self):
        self.assertGreater(len(document_pairs()), 10)

    def test_counterparts_quote_the_same_numbers(self):
        for english, portuguese in document_pairs():
            with self.subTest(document=str(english.relative_to(prose.REPO_ROOT))):
                self.assertEqual(
                    {"only_en": [], "only_pt_br": []},
                    difference(numbers_of(prose.read(english)), numbers_of(prose.read(portuguese))),
                )

    def test_counterparts_quote_the_same_inline_code(self):
        for english, portuguese in document_pairs():
            with self.subTest(document=str(english.relative_to(prose.REPO_ROOT))):
                self.assertEqual(
                    {"only_en": [], "only_pt_br": []},
                    difference(
                        inline_code_of(prose.read(english)), inline_code_of(prose.read(portuguese))
                    ),
                )


if __name__ == "__main__":
    unittest.main()
