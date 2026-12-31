"""Regression tests for the regex safety check: parser tree, cost budget, no traceback."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from communication.config.loader import ConfigurationError, validate_config
from communication.domain.regex_safety import UnsafePatternError, ensure_safe_pattern
from communication.domain.templating import MAX_REGEX_INPUT_CHARS, matches_specification
from tests.test_config_strictness import REPEATED_PIECES, is_safe, mutated

HIDDEN_BY_COMMENT_OR_VERBOSE = (
    "(?#[)a*a*a*a*b]",
    "(?x)#[\na*a*a*a*b]",
    "(?#[)(a+)+b]",
    "(?#[)a*a*a*b",
    "(?#[)a",
    "(?#note)^abc",
    "(?x)^abc",
    "(?x:a b)",
    "(?ix)^abc",
)
SLOW_ACCEPTED_BEFORE = (
    "(((a))){0,24}(((a))){0,24}(((a))){0,24}x",
    "((a)){0,24}((a)){0,24}((a)){0,24}x",
    "(a){0,24}(a){0,24}(a){0,24}x",
    "(?i)(a){0,24}(a){0,24}(a){0,24}x",
)
NEAR_THE_BUDGET = (
    "(a){0,10}(a){0,10}(a){0,10}x",
    "a{0,24}a{0,24}a{0,24}x",
    "(a)*b",
    "^a*a*b",
    "(?:(((a)))){97}[^a-z]",
    "a{0,4}a{0,4}[^a-z]",
    "^a{0,1000}a?a?b",
    "^(?:(a)|(a)){15}[^a-z]",
    "(?:ab){100}c",
    "(?i)^a{0,1000}b",
    "^.{0,700}(?:((.))){300}[^a-z]",
)
MAX_SEARCH_SECONDS = 1.0


def search_seconds(pattern: str) -> float:
    unit = "ab" if "ab" in pattern else "a"
    text = (unit * MAX_REGEX_INPUT_CHARS)[:MAX_REGEX_INPUT_CHARS]
    started = time.perf_counter()
    matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": text}})
    return time.perf_counter() - started


class TestTreeAnalysis(unittest.TestCase):
    def setUp(self) -> None:
        self.base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_comments_and_verbose_mode_end_in_a_configuration_error(self) -> None:
        for pattern in HIDDEN_BY_COMMENT_OR_VERBOSE:
            with self.subTest(pattern):
                with self.assertRaises(UnsafePatternError):
                    ensure_safe_pattern(pattern)
                raw = mutated("rules.0.when", {"path": "$.a", "regex": pattern})
                with self.assertRaises(ConfigurationError):
                    validate_config(raw, {}, base_dir=self.base_dir)

    def test_comment_or_verbose_prefix_never_changes_a_rejection(self) -> None:
        for prefix in ("(?#[)", "(?x)#[\n"):
            for first in REPEATED_PIECES:
                for second in REPEATED_PIECES:
                    pattern = f"{prefix}{first}{second}b]"
                    with self.subTest(pattern):
                        self.assertFalse(is_safe(pattern))

    def test_escaped_backslash_before_a_digit_is_not_a_backreference(self) -> None:
        for pattern in (r"^a\\1$", r"^(a)\\1$", r"^\\\\2"):
            with self.subTest(pattern):
                ensure_safe_pattern(pattern)
        for pattern in (r"(a)\1", r"(a)\\\1", r"(?P<n>a)(?P=n)", r"(a)?(?(1)b|c)"):
            with self.subTest(pattern):
                self.assertFalse(is_safe(pattern))

    def test_analyser_failure_is_a_rejection_and_not_a_traceback(self) -> None:
        for pattern in ("(?#[)a", "[", "(?#", "a{99999999999}", "(?<=a*)b"):
            with self.subTest(pattern[:20]):
                self.assertFalse(is_safe(pattern))


class TestCostBudget(unittest.TestCase):
    def test_patterns_that_were_accepted_and_slow_are_now_rejected_or_fast(self) -> None:
        for pattern in SLOW_ACCEPTED_BEFORE:
            with self.subTest(pattern):
                if is_safe(pattern):
                    self.assertLess(search_seconds(pattern), MAX_SEARCH_SECONDS)

    def test_bounded_group_repetitions_at_the_old_budget_are_rejected(self) -> None:
        for pattern in SLOW_ACCEPTED_BEFORE:
            with self.subTest(pattern):
                self.assertFalse(is_safe(pattern))

    def test_accepted_patterns_near_the_budget_stay_fast_on_the_largest_value(self) -> None:
        accepted = 0
        for pattern in NEAR_THE_BUDGET:
            with self.subTest(pattern):
                if not is_safe(pattern):
                    continue
                accepted += 1
                self.assertLess(search_seconds(pattern), MAX_SEARCH_SECONDS)
        self.assertGreaterEqual(accepted, 6)

    def test_unbounded_quantifier_is_rejected_and_bounded_rewrites_load(self) -> None:
        unbounded = (
            r"order-\d+-shipped", r"[a-z]+@example\.com", r"^[A-Z]{2}-\d+-[a-z]+$", r"(?i)error: .*",
            r"^[a-z]+@example\.com", r"(?i)^error: .*", "^order-.*$",
        )
        for pattern in unbounded:
            with self.subTest(pattern):
                self.assertFalse(is_safe(pattern))
        bounded = (
            r"order-\d{1,12}-shipped", r"^[a-z]{1,64}@example\.com", r"^[A-Z]{2}-\d{1,9}-[a-z]{1,32}$",
            r"(?i)^error: .{0,400}", "^order-.{0,400}$",
        )
        for pattern in bounded:
            with self.subTest(pattern):
                ensure_safe_pattern(pattern)

    def test_documented_rejections_and_their_rewrites_behave_as_the_docs_say(self) -> None:
        documented = {
            ".*error.*": ("error",),
            r"^\d+(\.\d+)?$": (r"^\d{1,12}(\.\d{1,6}|)$",),
            r"[a-z]+@example\.com": (r"^[a-z]{1,64}@example\.com$",),
        }
        for rejected, rewrites in documented.items():
            with self.subTest(rejected):
                self.assertFalse(is_safe(rejected))
                for rewrite in rewrites:
                    ensure_safe_pattern(rewrite)
                    self.assertLess(search_seconds(rewrite), MAX_SEARCH_SECONDS)


if __name__ == "__main__":
    unittest.main()
