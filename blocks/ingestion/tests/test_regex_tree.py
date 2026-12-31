"""Regex safety check: verdicts come from the parsed tree and the accepted worst case stays fast."""

from __future__ import annotations

import re
import time
import unittest

from ingestion.domain.regex_safety import MAX_REGEX_INPUT_LENGTH, is_safe_regex

LONGEST_A = "a" * MAX_REGEX_INPUT_LENGTH
LONGEST_AB = "ab" * (MAX_REGEX_INPUT_LENGTH // 2)
ACCEPTED_WORST_CASE_SECONDS = 0.5


class TestVerdictComesFromTheParsedTree(unittest.TestCase):
    def test_escaped_backslash_followed_by_a_digit_is_not_a_backreference(self) -> None:
        for pattern in (r"^C:\\1data", r"\\1", r"^[a-z]{1,8}\\9$"):
            with self.subTest(pattern=pattern):
                self.assertTrue(is_safe_regex(pattern))

    def test_real_backreferences_and_conditionals_are_still_rejected(self) -> None:
        for pattern in (r"(a)\1", r"(a)\\\1", "(?P<n>a)(?P=n)", "(a)?(?(1)b|c)"):
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_verbose_marker_inside_a_character_class_and_escaped_comment_marker_are_literals(self) -> None:
        for pattern in ("[(?x)]", r"\(\?#", "^[(?][#]x"):
            with self.subTest(pattern=pattern):
                self.assertTrue(is_safe_regex(pattern))

    def test_the_literal_text_of_a_comment_opening_is_refused_even_inside_a_character_class(self) -> None:
        # The parser drops comments from the tree, so the opening is refused wherever it appears.
        for pattern in ("^[(?#]x", r"\(?#"):
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_inline_comment_and_verbose_flag_are_rejected_outright(self) -> None:
        for pattern in ("a(?#note)b", "(?x)a", "(?x: a )", "(?i-x:a)", r"\\(?#x)"):
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_optional_group_is_rejected_and_its_rewrite_with_an_empty_alternative_is_accepted(self) -> None:
        rewrites = (
            (r"^(BR|US)?\d{5}$", r"^(BR|US|)\d{5}$"),
            ("^(?:created|updated){0,1}$", "^(?:created|updated|)$"),
            (r"^v\d{1,9}(\.\d{1,9})?$", r"^v\d{1,9}(\.\d{1,9}|)$"),
        )
        for rejected, accepted in rewrites:
            with self.subTest(pattern=rejected):
                self.assertFalse(is_safe_regex(rejected))
                self.assertTrue(is_safe_regex(accepted))

    def test_ordinary_unbounded_patterns_stay_rejected_and_their_bounded_rewrite_is_accepted(self) -> None:
        rewrites = (
            (r"^\d+\.\d+$", r"^\d{1,20}\.\d{1,20}$"),
            (r"^[a-z]+-[0-9]+$", r"^[a-z]{1,40}-[0-9]{1,20}$"),
            ("ORDER_.+", "^.*ORDER_."),
            (r"^v\d+(\.\d+)?$", r"^v\d{1,9}(\.\d{1,9}|)$"),
        )
        for rejected, accepted in rewrites:
            with self.subTest(pattern=rejected):
                self.assertFalse(is_safe_regex(rejected))
                self.assertTrue(is_safe_regex(accepted))

    def test_a_pattern_the_parser_warns_about_or_cannot_parse_is_rejected_without_a_traceback(self) -> None:
        for pattern in ("a(?i)b", "(", "[[a]&&b]", "(?P<n", "a{2,1}", None, 7):
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_alternation_of_single_characters_costs_what_the_matcher_runs(self) -> None:
        # The parser turns "a|b|c|d" into one character set, so the matcher runs it in linear time.
        for pattern in ("(a|b|c|d)" * 8, "(?:x|y|z)" * 20):
            with self.subTest(pattern=pattern):
                self.assertTrue(is_safe_regex(pattern))
                self.assert_fast(pattern, LONGEST_A)

    def assert_fast(self, pattern: str, value: str) -> None:
        started = time.perf_counter()
        re.search(pattern, value)
        self.assertLess(time.perf_counter() - started, ACCEPTED_WORST_CASE_SECONDS)


class TestBudgetBoundsCost(unittest.TestCase):
    CANDIDATES = (
        ("^[ab]*[ab]?[ab]?[ab]?(?:[ab][ab]){120}c", LONGEST_AB),
        ("^[ab]*(?:[ab][ab]){900}c", LONGEST_AB),
        ("^a*a?a?a?a?a?a?a?a?c", LONGEST_A),
        ("a?a?a?a?a?a?a?a?c", LONGEST_A),
        ("^a*" + "a" * 250 + "c", LONGEST_A),
        ("^(?:a|ab)?(?:a|ab)?(?:a|ab)?(?:a|ab)?(?:a|ab)?(?:a|ab)?a*c", LONGEST_A),
        ("(?:a|ab)?(?:a|ab)?(?:a|ab)?a{1,3}c", LONGEST_A),
        ("^" + "(?:a|aa)?" * 9 + "c", LONGEST_A),
        ("^.*" + "[ab]{60}" * 30 + "c", LONGEST_AB),
        ("a{1,60}a{1,60}c", LONGEST_A),
        ("^a*a{1,2000}c", LONGEST_A),
        ("^(?=a{1,2000}c)a*c", LONGEST_A),
        ("a*a*c", LONGEST_A),
        ("^" + "a?" * 24 + "c", LONGEST_A),
        ("^[ab]*(?:[ab][ab]){390}c", LONGEST_AB),
        ("^(?:a?){19}c", LONGEST_A),
        ("(?:a|ab){8}c", LONGEST_A),
        ("^a{0,60}a{0,60}a{0,30}c", LONGEST_A),
        ("^a*a{50}c", LONGEST_A),
        ("^[ab]*(?:[ab][ab]){15}c", LONGEST_AB),
        ("(?:a|ab){7}c", LONGEST_A),
        ("^a{0,60}a{0,60}a{0,29}c", LONGEST_A),
        ("^order-.*$", LONGEST_A),
    )

    def test_every_candidate_is_either_rejected_or_fast_on_the_longest_value(self) -> None:
        accepted = 0
        for pattern, value in self.CANDIDATES:
            with self.subTest(pattern=pattern):
                if not is_safe_regex(pattern):
                    continue
                accepted += 1
                started = time.perf_counter()
                re.search(pattern, value)
                self.assertLess(time.perf_counter() - started, ACCEPTED_WORST_CASE_SECONDS)
        self.assertGreaterEqual(accepted, 5)


if __name__ == "__main__":
    unittest.main()
