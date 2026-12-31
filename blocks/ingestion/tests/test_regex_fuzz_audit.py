"""Fuzz audit of the regex cost model: zero-width repetitions, deep groups and {1} wrappers, through the public loader."""

from __future__ import annotations

import re
import time
import unittest
from typing import Any
from unittest import mock

from ingestion.config.loader import ConfigurationError, validate_config
from ingestion.domain import regex_safety
from ingestion.domain.regex_safety import MAX_REGEX_INPUT_LENGTH
from ingestion.domain.specification import matches_specification

from tests.test_config_strictness import base_config

N = MAX_REGEX_INPUT_LENGTH
ALL_A = "a" * N
ACCEPTED_WORST_CASE_SECONDS = 0.5


def nested(opening: str, depth: int, closing: str = ")") -> str:
    return opening * depth + "a" + closing * depth


ZERO_WIDTH_REPETITIONS = (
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
    "^(?:a{0}){2}b",
    r"^(?:\b){2}a",
    "^(?:$){2}",
    "^(?>){2}a",
)

DEEP_GROUPS = (
    "a{0,8}(?:" + nested("(", 110) + "){500}b$",
    "a{0,8}(?:" + nested("(", 30) + "){500}b$",
    "^a{0,36}a{0,36}(?:" + nested("(", 110) + "){4000}b$",
    "(?:" + nested("(", 110) + "){2000}b",
    "a{0,4}(?:" + nested("(", 30) + "){500}b$",
    "a{0,3}" + nested("(", 100) + "{1200}b",
    "a{0,3}" + nested("(", 30) + "{1200}b",
    "a{0,3}" + nested("(?>", 30) + "{780}b",
    "a{0,3}" + nested("(", 50) + "{780}b",
    "a{0,3}" + nested("(?>", 16) + "{1200}b",
    "^" + nested("(", 9) + "$",
    "^" + nested("(?i:", 9) + "$",
    "^" + nested("(?>", 9) + "$",
    "^(?i:(?>((?i:(?>((?i:(?>(a)))))))))$",
)

ONE_WRAPPERS = (
    "(?:a|)(?:" + nested("(?:", 28, "){1}") + "){2400}$",
    "(?s)(?:a|)(?:(?:(?:a){1}){1}){2400}$",
    "(?s)a?(?:(?:(?:a){1}){1}){1365}[^a-z]",
)

ORDINARY_PATTERNS = (
    "^[a-z0-9-]{1,64}$",
    "^order-[0-9]{1,12}$",
    "^(BR|US)[0-9]{5}$",
    "^approved$",
    r"^[A-Z]{3}-\d{4}$",
    "^" + nested("(", 8) + "$",
    "^(?:ab){3}(?:c|)$",
)


def config_with(pattern: Any) -> dict[str, Any]:
    config = base_config()
    config["inputs"][0]["when"] = {"path": "$.a", "regex": pattern}
    return config


def fastest_of_two_matches(pattern: str, value: str) -> float:
    """Two runs, the faster one counts: the limit is about the matcher, not about a busy machine."""
    elapsed = []
    for _ in range(2):
        re.purge()
        started = time.perf_counter()
        matches_specification({"path": "$.v", "regex": pattern}, {"data": {"v": value}})
        elapsed.append(time.perf_counter() - started)
    return min(elapsed)


def budget_shapes() -> tuple[tuple[str, str], ...]:
    """The audit's shapes, each sized to the largest count the loader still accepts."""
    families = (
        (lambda n: "a{0,3}" + nested("(", 8) + "{%d}b" % n, ALL_A),
        (lambda n: "a{0,3}" + nested("(?>", 8) + "{%d}b" % n, ALL_A),
        (lambda n: "a{0,8}(?:" + nested("(", 7) + "){%d}b$" % n, ALL_A),
        (lambda n: "(?:" + nested("(", 7) + "){%d}b" % n, ALL_A),
        (lambda n: "(?:a|)(?:" + nested("(?:", 7, "){1}") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:(?:(?:a){1}){1}){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "a?(?:a){%d}c" % n, ALL_A),
        (lambda n: "a?a{%d}b" % n, ALL_A),
        (lambda n: "a{0,3}a{%d}b" % n, ALL_A),
        (lambda n: "a{0,7}(?:aa){%d}b" % n, ALL_A),
        (lambda n: "^a*a{%d}c" % n, ALL_A),
        (lambda n: "^a*(?:" + nested("(", 7) + "){%d}c" % n, ALL_A),
        (lambda n: "^a*(?:" + nested("(?:", 7, "){1}") + "){%d}c" % n, ALL_A),
        (lambda n: "^a{0,60}a{0,60}(?:" + nested("(", 7) + "){%d}b$" % n, ALL_A),
        (lambda n: "^" + "a?" * n + "c", ALL_A),
        (lambda n: "a?" * n + "c", ALL_A),
        (lambda n: "^(?:a?){%d}c" % n, ALL_A),
        (lambda n: "(?:a|b)(?:(?i:a){2}){%d}b" % n, ALL_A),
        (lambda n: "(?:a|)(?:" + nested("(?:", 28, "){1}") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:" + nested("(", 7, "){1}") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:" + nested("(?>", 7, "){1}") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:" + nested("(?:", 7, "){1}?") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:" + nested("(?:", 7, "){1}+") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:" + nested("(?:", 3, "){1}") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:(?:a){1}){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:(?:(?:aa){1}){1}){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?:a|)(?:(?:(?:a){2}){2}){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "(?i)(?:a|)(?:" + nested("(?:", 7, "){1}") + "){%d}$" % n, "a" * (N - 1) + "b"),
        (lambda n: "^a*(?:" + nested("(?:", 28, "){1}") + "){%d}c" % n, ALL_A),
    )
    shapes = []
    for build, value in families:
        low, high = 0, N
        while low < high:  # largest accepted count
            middle = (low + high + 1) // 2
            pattern = build(middle)
            if len(pattern) <= regex_safety.MAX_REGEX_LENGTH and regex_safety.is_safe_regex(pattern):
                low = middle
            else:
                high = middle - 1
        if low:
            shapes.append((build(low), value))
    return tuple(shapes)


class TestFuzzAuditPatternsAreRejectedByTheLoader(unittest.TestCase):
    def assert_rejected(self, patterns: tuple[str, ...]) -> None:
        for pattern in patterns:
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError):
                    validate_config(config_with(pattern))

    def test_a_repetition_whose_body_can_match_the_empty_string_is_rejected(self) -> None:
        self.assert_rejected(ZERO_WIDTH_REPETITIONS)

    def test_groups_nested_deeper_than_eight_levels_are_rejected(self) -> None:
        self.assert_rejected(DEEP_GROUPS)

    def test_one_time_repetition_wrappers_under_a_large_count_are_rejected(self) -> None:
        self.assert_rejected(ONE_WRAPPERS)

    def test_message_names_the_empty_body_and_the_nesting(self) -> None:
        with self.assertRaises(ConfigurationError) as raised:
            validate_config(config_with("^(){5}a"))
        self.assertIn("empty", str(raised.exception))
        with self.assertRaises(ConfigurationError) as raised:
            validate_config(config_with("^" + nested("(", 9) + "$"))
        self.assertIn("8", str(raised.exception))

    def test_every_pattern_is_rejected_when_the_parser_is_unavailable(self) -> None:
        with mock.patch.object(regex_safety, "_parser", None):
            self.assert_rejected(ORDINARY_PATTERNS)

    def test_the_module_reaches_the_parser_only_through_getattr(self) -> None:
        with open(regex_safety.__file__, encoding="utf-8") as source_file:
            source = source_file.read()
        self.assertIn('getattr(re, "_parser", None)', source)
        for forbidden in ("sre_parse", "importlib", "from re import", "__import__"):
            self.assertNotIn(forbidden, source)


class TestOrdinaryPatternsStillLoad(unittest.TestCase):
    def test_ordinary_patterns_are_accepted_by_the_loader(self) -> None:
        for pattern in ORDINARY_PATTERNS:
            with self.subTest(pattern=pattern):
                validate_config(config_with(pattern))


class TestAcceptedWorstShapesAreFast(unittest.TestCase):
    def test_the_largest_accepted_pattern_of_each_audit_shape_runs_under_the_target(self) -> None:
        shapes = budget_shapes()
        self.assertGreaterEqual(len(shapes), 15)
        for pattern, value in shapes:
            with self.subTest(pattern=pattern):
                validate_config(config_with(pattern))
                self.assertLess(fastest_of_two_matches(pattern, value), ACCEPTED_WORST_CASE_SECONDS)


if __name__ == "__main__":
    unittest.main()
