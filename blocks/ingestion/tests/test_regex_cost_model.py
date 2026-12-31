"""Regex cost model: starts x choices x length on the parser tree, checked through the public loader."""

from __future__ import annotations

import re
import time
import unittest
from typing import Any

from ingestion.config.loader import ConfigurationError, validate_config
from ingestion.domain.regex_safety import MAX_REGEX_INPUT_LENGTH
from ingestion.domain.specification import matches_specification

from tests.test_config_strictness import base_config

N = MAX_REGEX_INPUT_LENGTH
ALL_A = "a" * N
ALL_AB = "ab" * (N // 2)
DIGITS = "1" * N

# Patterns the audits found accepted and slow, or hidden behind a comment or the verbose flag.
AUDIT_PATTERNS = (
    "^[ab]*[ab]*" + "(?=(?:[ab][ab]){170})" * 11 + "c$",
    "^[ab]*[ab]*(?:[ab][ab]){170}c$",
    "^[ab]*[ab]*" + "(?=(?:[ab][ab]){170})" * 3 + "c$",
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
    "^(?:a?){19}c",
    "(?:a?a?){4}(?:(((a))))c",
    "(a?){9}",
)

ORDINARY_PATTERNS = (
    "^[a-z0-9-]{1,64}$",
    "^order-[0-9]{1,12}$",
    "^(BR|US)[0-9]{5}$",
    "^approved$",
    r"^v[0-9]{1,9}\.[0-9]{1,9}$",
    r"^[A-Z]{3}-\d{4}$",
    "^order-.*$",
    r"^\d{4}-\d{2}-\d{2}T",
    "^(?:created|updated|deleted)$",
    "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}$",
    r"\.pdf$",
    "^https?://[a-z0-9.-]{1,60}/orders/",
)

REJECTED_CONSTRUCTS = (
    r"(a)\1",
    "(?P<n>a)(?P=n)",
    "(a)?(?(1)b|c)",
    "^(?=a)a",
    "^(?!a)b",
    "(?<=a)b",
    "(?<!a)b",
    "^(ab)*c",
    "^(?:ab)?c",
    "^(a|b){1,3}c",
    "^(?:a{2}){1,2}$",
    "^(a+)+$",
    "a(?#note)b",
    "(?x)a",
    "(?x: a )",
    "(",
    "a{2,1}",
)

# Accepted patterns of different shapes, each with the input that makes the matcher work hardest.
WORST_ACCEPTED = (
    ("^a*c", ALL_A),
    ("^order-.*$", "order-" + "x" * (N - 7) + "\n\n"),
    ("^a*" + "a" * 50 + "c", ALL_A),
    ("^a*a{50}c", ALL_A),
    ("^[ab]*(?:[ab][ab]){15}c", ALL_AB),
    ("^.*?(?:(.)(.)){10}!", ALL_A),
    ("^[ab]*(?:[ab][ab]|[ab]c){15}c", ALL_AB),
    ("^" + "a?" * 18 + "c", ALL_A),
    ("^(?:a|ab|abc){11}d", "abc" * (N // 3)),
    ("^(?:((((a))))|((((a))))((((a))))){16}c", ALL_A),
    ("^a{0,60}a{0,60}a{0,29}c", ALL_A),
    ("a?" * 8 + "c", ALL_A),
    (r"\d{1,9}\.\d{1,9}x", DIGITS),
    ("(?:a|ab){7}c", ALL_A),
    ("(a|aa)" * 7 + "c", ALL_A),
    ("(?:((((a))))|((((a))))((((a))))){5}c", ALL_A),
    ("(?i)(?:((((\u00e9))))|((((\u00e9))))((((\u00e9))))){5}c", "\u00e9" * N),
    ("(?:ab){1000}c", ALL_AB),
    ("[a-z]{80}" * 20 + "c", ALL_A),
    ("(?i)[^\\W\\d_]{0,63}b", "\u00e9" * N),
    ("((((a{0,3}))))((((a{0,3}))))((((a{0,3}))))x", ALL_A),
    ("(?:(?:(?:a|b)c|d)e|f){3}g", "ace" * (N // 3)),
)


def config_with(pattern: Any) -> dict[str, Any]:
    config = base_config()
    config["inputs"][0]["when"] = {"path": "$.a", "regex": pattern}
    return config


class TestAuditPatternsAreRejectedByTheLoader(unittest.TestCase):
    def test_slow_or_hidden_patterns_from_the_audits_no_longer_load(self) -> None:
        for pattern in AUDIT_PATTERNS:
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError):
                    validate_config(config_with(pattern))

    def test_constructs_outside_the_model_are_rejected_with_a_configuration_error(self) -> None:
        for pattern in REJECTED_CONSTRUCTS:
            with self.subTest(pattern=pattern):
                with self.assertRaises(ConfigurationError):
                    validate_config(config_with(pattern))

    def test_message_names_the_reason_and_the_rewrite(self) -> None:
        with self.assertRaises(ConfigurationError) as raised:
            validate_config(config_with("order-.*"))
        message = str(raised.exception)
        self.assertIn("inputs[0].when.regex", message)
        self.assertIn("cost", message)
        self.assertIn("anchor", message)
        self.assertIn("bound", message)
        with self.assertRaises(ConfigurationError) as raised:
            validate_config(config_with("^(ab)*c"))
        self.assertIn("single character", str(raised.exception))


class TestOrdinaryPatternsLoad(unittest.TestCase):
    def test_ordinary_patterns_are_accepted_by_the_loader(self) -> None:
        self.assertGreaterEqual(len(ORDINARY_PATTERNS), 10)
        for pattern in ORDINARY_PATTERNS:
            with self.subTest(pattern=pattern):
                validate_config(config_with(pattern))

    def test_documented_rejections_and_their_rewrites_behave_as_the_docs_say(self) -> None:
        rewrites = (
            ("order-.*", "^order-.*"),
            (r"^\d+\.\d+$", r"^\d{1,20}\.\d{1,20}$"),
            (r"^v\d+(\.\d+)?$", r"^v\d{1,9}(\.\d{1,9}|)$"),
        )
        for rejected, accepted in rewrites:
            with self.subTest(pattern=rejected):
                with self.assertRaises(ConfigurationError):
                    validate_config(config_with(rejected))
                validate_config(config_with(accepted))


class TestAcceptedWorstCasesAreFast(unittest.TestCase):
    def test_each_accepted_worst_case_runs_in_under_a_second(self) -> None:
        self.assertGreaterEqual(len(WORST_ACCEPTED), 12)
        for pattern, value in WORST_ACCEPTED:
            with self.subTest(pattern=pattern):
                validate_config(config_with(pattern))
                re.purge()
                started = time.perf_counter()
                matches_specification({"path": "$.v", "regex": pattern}, {"data": {"v": value}})
                self.assertLess(time.perf_counter() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
