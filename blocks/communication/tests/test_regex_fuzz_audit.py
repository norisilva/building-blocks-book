"""Regression tests for the fuzz audit of the regex cost model, through the public loader."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from communication.config.loader import ConfigurationError, validate_config
from communication.domain import regex_safety
from communication.domain.templating import MAX_REGEX_INPUT_CHARS, matches_specification
from tests.test_config_strictness import mutated

N = MAX_REGEX_INPUT_CHARS


def nested(depth: int, opening: str = "(", body: str = "a") -> str:
    return opening * depth + body + ")" * depth


ZERO_WIDTH_REPETITIONS = (
    r"^(?:\b){100000000}a$",
    r"^(?:\b){1000000000}[a-z]{1,40}$",
    r"^(?:\b){100000000}a",
    "(?:^){100000000}a",
    "^(){100000000}a",
    "(?:()){1000000000}a",
    "^(^){4294967294}a",
    "^(?:(?:){60000}){60000}",
    r"(?:(?:\b\b\b\b){60000}){60000}a",
    r"^(\b\b\b\b){1000000000}a",
    "(?:(?:){2000}){2000}x",
    "^(?:(?:(?:){2000}){2000}){2000}$",
    "a?(?:){65535}c",
    "^a*((?:((?:(?:(?>a{0}){1}){100})){1}){64}){2}b",
    r"^((?:(?>(?:(?>\b){16}){100}){100}){2000}){64}",
    "(?:(?>(?>a{0}){64}){16}){8}$",
    r"((?:(?:((){64}){8}){1})){64}\Z",
    "^(?:a|){3}b",
    "^(?:a?){3}b",
    "^(?:a{0}){2}b",
    "^(?:(?:(?:)|a){1}){2}b",
    "^(?>){2}b",
    r"^(?:\Z){2}",
    r"^(?:\B){2}b",
)
NESTED_GROUPS = (
    "a{0,8}(?:" + nested(110) + "){500}b$",
    "a{0,8}(?:" + nested(30) + "){500}b$",
    "a{0,4}(?:" + nested(30) + "){500}b$",
    "^a{0,36}a{0,36}(?:" + nested(110) + "){4000}b$",
    "(?:" + nested(110) + "){2000}b",
    "a{0,3}" + nested(100) + "{1200}b",
    "a{0,3}" + nested(30) + "{1200}b",
    "a{0,3}" + nested(30) + "{780}b",
    "a{0,3}" + nested(50) + "{780}b",
    "a{0,3}" + nested(50) + "{600}b",
    "a{0,3}" + nested(30, "(?>") + "{780}b",
    "a{0,3}" + nested(30, "(?>") + "{600}b",
    "a{0,3}" + nested(50, "(?>") + "{600}b",
    "a{0,3}" + nested(16, "(?>") + "{1200}b",
    "^" + nested(30) + "$",
    "^" + nested(100) + "$",
    "^" + nested(9) + "$",
    "^" + nested(9, "(?>") + "$",
)
ONE_WRAPPERS = (
    "(?:a|)(?:" + "(?:" * 28 + "a" + "){1}" * 28 + "){2400}$",
    "(?s)(?:a|)(?:(?:(?:a){1}){1}){2400}$",
    "(?s)a?(?:(?:(?:a){1}){1}){1365}[^a-z]",
    "^" + "(?:" * 9 + "ab" + "){1}" * 9 + "$",
)
ORDINARY = (
    "^[a-z0-9-]{1,64}$",
    "^order-[0-9]{1,12}$",
    "^(BR|US)[0-9]{5}$",
    "^approved$",
    r"^[A-Z]{3}-\d{4}$",
    r"^v[0-9]{1,9}\.[0-9]{1,9}$",
    "^order-.{0,400}$",
    r"^\d{1,12}(\.\d{1,6}|)$",
    "^(?:[0-9a-f]{2}){16}$",
    "^" + nested(8) + "$",
    "^(?:" + nested(8) + "){2}$",
    "^a{0}b$",
    r"^\bab\b$",
)
# (pattern, unit of the adversarial value): accepted shapes built from the audit, near the budget.
WORST_SHAPES = (
    ("(?:((a))){97}b", "a"),
    ("a{0,3}(a){39}b", "a"),
    ("(?:(?:(?:a){1}){1}){122}$", "a"),
    ("a?(?:(?:ab){1}){40}c", "ab"),
    ("^a{0,300}((((a)))){200}b", "a"),
    ("^" + "a?" * 9 + "(((a))){100}b", "a"),
    ("a?a?a?a?a{20}c", "a"),
    ("(?i)a{0,3}[^\\W\\d_]{100}[^a-z]", "a"),
    ("^a{0,36}a{0,36}((((a)))){200}b$", "a"),
    (r"a?a?(?:[^\W\d_]{2}){39}[^a-z]", "a"),
    (r"a{0,3}(?:(?:[^\W\d_]{2}){2}){17}$", "a"),
    (r"^a{0,36}a{0,36}[^\W\d_]{1388}$", "a"),
    (r"(?:(?:[^\W\d_]{2}){2}){69}!", "a"),
    ("(?:" * 8 + "[ab]" + "){1}" * 7 + "){60}[^a-z]", "ab"),
    ("(?:a|)" + "(?:" * 8 + "[ab]" + "){1}" * 7 + "){30}$", "ab"),
)
MAX_SEARCH_SECONDS = 0.5


class TestRegexFuzzAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def load(self, pattern: str) -> None:
        raw = mutated("rules.0.when", {"path": "$.a", "regex": pattern})
        validate_config(raw, {}, base_dir=self.base_dir)

    def assert_all_rejected(self, patterns: tuple[str, ...]) -> None:
        for pattern in patterns:
            with self.subTest(pattern[:48]):
                with self.assertRaises(ConfigurationError):
                    self.load(pattern)

    def test_repetition_of_a_body_that_can_match_empty_is_rejected(self) -> None:
        self.assert_all_rejected(ZERO_WIDTH_REPETITIONS)

    def test_zero_width_rejection_names_the_reason(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "can match the empty string"):
            self.load("^(){3}a")

    def test_deeply_nested_groups_are_rejected(self) -> None:
        self.assert_all_rejected(NESTED_GROUPS)

    def test_nesting_rejection_names_the_limit(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "more than 8 levels"):
            self.load("^" + nested(9) + "$")

    def test_one_count_wrappers_are_rejected(self) -> None:
        self.assert_all_rejected(ONE_WRAPPERS)

    def test_ordinary_patterns_load(self) -> None:
        for pattern in ORDINARY:
            with self.subTest(pattern):
                self.load(pattern)

    def test_groups_and_group_iterations_are_charged(self) -> None:
        cost = regex_safety.estimated_search_cost
        self.assertEqual(cost("^a$"), 1)
        self.assertEqual(cost("^(a)$"), 2)
        self.assertEqual(cost("^(?>(a))$"), 3)
        self.assertEqual(cost("^a{5}$"), 5)
        self.assertEqual(cost("^(?:ab){5}$"), 15)
        self.assertEqual(cost("^(a){5}$"), 15)
        self.assertEqual(cost("^(?:(?:ab){1}){1}$"), 4)

    def test_budget_is_the_measured_one(self) -> None:
        self.assertEqual(regex_safety.MAX_SEARCH_COST, 2_000_000)

    def test_without_the_parser_every_pattern_is_a_configuration_error(self) -> None:
        with mock.patch.object(regex_safety, "_parser", None):
            self.assert_all_rejected(ORDINARY)
            with self.assertRaisesRegex(ConfigurationError, "parser"):
                self.load("^approved$")

    def test_accepted_worst_shapes_are_fast_on_the_largest_value(self) -> None:
        for pattern, unit in WORST_SHAPES:
            with self.subTest(pattern[:48]):
                self.load(pattern)
                best = min(self.search_seconds(pattern, (unit * N)[:N]) for _ in range(2))
                self.assertLess(best, MAX_SEARCH_SECONDS)

    @staticmethod
    def search_seconds(pattern: str, text: str) -> float:
        started = time.perf_counter()
        matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": text}})
        return time.perf_counter() - started


if __name__ == "__main__":
    unittest.main()
