"""Regression tests for the regex cost model: starts x choices x length on the parser tree."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from communication.config.loader import ConfigurationError, validate_config
from communication.domain.templating import MAX_REGEX_INPUT_CHARS, matches_specification
from tests.test_config_strictness import mutated

N = MAX_REGEX_INPUT_CHARS
LOOKAHEAD = "(?=(?:[ab][ab]){170})"
AUDIT_SLOW_OR_HIDDEN = (
    "^[ab]*[ab]*" + LOOKAHEAD * 11 + "c$",
    "^[ab]*[ab]*" + LOOKAHEAD * 3 + "c$",
    "^[ab]*[ab]*(?:[ab][ab]){170}c$",
    "^.*.*(?:..){170}c$",
    "(?#[)a*a*a*a*b]",
    "(?x)#[\na*a*a*a*b]",
    "(?#[)(a+)+b]",
    "(?#[)a*a*a*b",
    "(?#[)a",
    "(((a))){0,24}(((a))){0,24}(((a))){0,24}x",
    "((a)){0,24}((a)){0,24}((a)){0,24}x",
    "(a){0,24}(a){0,24}(a){0,24}x",
    "(?i)(a){0,24}(a){0,24}(a){0,24}x",
    "a*(a){1365}b",
    "a*(?:aa){600}b",
    "a*(?:a{40}){34}b",
    ".*(?:[0-9a-f]{2}){32}$",
    "a*a?a{1300}b",
    r"\w+(?:\w\w){16}@",
    ".*[0-9a-f]{64}$",
    "a*a{1365}b",
)
REJECTED_CONSTRUCTS = (
    r"^(a)\1$",
    r"^(?P<n>a)(?P=n)$",
    "^(a)?(?(1)b|c)$",
    "^(?=a)a$",
    "^(?!a)b$",
    "^(?<=a)b$",
    "^(?<!a)b$",
    "^(ab)*$",
    "^(ab)+$",
    "^(ab)?$",
    "^(?:ab){1,3}$",
    "^(?:a|bc){2,}$",
    "^(a+)+$",
    "^(?x: a b)$",
    "(?x)^ab$",
    "^a(?#note)b$",
    "[",
    "a{99999999999}",
)
ORDINARY = (
    "^[a-z0-9-]{1,64}$",
    "^order-[0-9]{1,12}$",
    "^(BR|US)[0-9]{5}$",
    "^approved$",
    r"^v[0-9]{1,9}\.[0-9]{1,9}$",
    r"^[A-Z]{3}-\d{4}$",
    "^order-.{0,400}$",
    "approved",
    "(?i)^(approved|rejected|pending)$",
    r"^\d{4}-\d{2}-\d{2}T",
    r"\Aerror: [a-z ]{1,40}\Z",
    "^(?:[0-9a-f]{2}){16}$",
)
DOCUMENTED_REWRITES = {
    ".*error.*": "error",
    r"^\d+(\.\d+)?$": r"^\d{1,12}(\.\d{1,6}|)$",
    r"[a-z]+@example\.com": r"^[a-z]{1,64}@example\.com$",
}
# (pattern, adversarial value builder): accepted shapes near the budget.
WORST_CASES = (
    ("^.{0,1000}x$", "a"),
    ("^a{0,1000}" + "a" * 200 + "b", "a"),
    ("^.{0,700}(?:(a)){300}b", "a"),
    ("(?:(a)){160}b", "a"),
    ("(((a))){97}b", "a"),
    ("a{480}b", "a"),
    ("^" + "a?" * 15 + "b", "a"),
    ("^(?:(a)|(a)){15}b", "a"),
    ("^(?:a{1,2}){14}b", "a"),
    ("(?:(((a)))){97}[^a-z]", "a"),
    ("^.{0,700}(?:((.))){300}[^a-z]", "a"),
    ("(?:(?:a|b){1}){7}[^a-z]", "a"),
    ("(?i)(?:(\\w)){160}[^a-z]", "a"),
    ("a{0,4}a{0,4}x", "a"),
    ("(?i)a{0,4}a{0,4}x", "a"),
    (r"^\w{0,1000}" + r"\w" * 100 + "!", "a"),
    (r"(?:[^\W\d_]{2}){160}!", "a"),
    ("(?:ab|ac|ad){5}x", "ab"),
    ("^(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)(?:a|b)[ab]{0,9}x", "ab"),
    ("^.{0,1000}?" + "[ab]" * 60 + "c", "ab"),
)
MAX_SEARCH_SECONDS = 1.0


class TestRegexCostModel(unittest.TestCase):
    def setUp(self) -> None:
        self.base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def load(self, pattern: str) -> None:
        raw = mutated("rules.0.when", {"path": "$.a", "regex": pattern})
        validate_config(raw, {}, base_dir=self.base_dir)

    def test_audit_patterns_slow_or_hidden_by_comment_are_rejected(self) -> None:
        for pattern in AUDIT_SLOW_OR_HIDDEN:
            with self.subTest(pattern[:40]):
                with self.assertRaises(ConfigurationError):
                    self.load(pattern)

    def test_unsupported_constructs_are_rejected_as_configuration_errors(self) -> None:
        for pattern in REJECTED_CONSTRUCTS:
            with self.subTest(pattern[:40]):
                with self.assertRaises(ConfigurationError):
                    self.load(pattern)

    def test_ordinary_patterns_load(self) -> None:
        for pattern in ORDINARY:
            with self.subTest(pattern):
                self.load(pattern)

    def test_error_names_the_reason_and_the_rewrite(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, r"rules\[0\]\.when\.regex.*anchor.*bound"):
            self.load("a*a*b")
        with self.assertRaisesRegex(ConfigurationError, "lookahead or lookbehind"):
            self.load("^(?=a)a$")
        with self.assertRaisesRegex(ConfigurationError, "backreference"):
            self.load(r"^(a)\1$")

    def test_documented_rejections_and_rewrites(self) -> None:
        for rejected, rewrite in DOCUMENTED_REWRITES.items():
            with self.subTest(rejected):
                with self.assertRaises(ConfigurationError):
                    self.load(rejected)
                self.load(rewrite)

    def test_anchor_does_not_count_under_multiline_or_alternation(self) -> None:
        self.load("^a{0,1000}b")
        for pattern in ("(?m)^a{0,1000}b", "^a{0,1000}b|c{0,1000}d", "a{0,1000}b"):
            with self.subTest(pattern):
                with self.assertRaises(ConfigurationError):
                    self.load(pattern)

    def test_accepted_worst_cases_are_fast_on_the_largest_value(self) -> None:
        self.assertGreaterEqual(len(WORST_CASES), 12)
        for pattern, unit in WORST_CASES:
            with self.subTest(pattern[:40]):
                self.load(pattern)
                text = (unit * N)[:N]
                started = time.perf_counter()
                matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": text}})
                self.assertLess(time.perf_counter() - started, MAX_SEARCH_SECONDS)


if __name__ == "__main__":
    unittest.main()
