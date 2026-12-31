"""Regex cost model of `when`: starts x choices x length over the parser tree, checked through the public loader."""

from __future__ import annotations

import time
import unittest
from typing import Any
from unittest import mock

from distributor.config.loader import ConfigurationError, validate_config
from distributor.domain.projection import matches_specification
from distributor.domain.regex_safety import MAX_REGEX_INPUT_CHARS, REGEX_COST_BUDGET, is_safe_regex, regex_rejection
from tests.test_config_contract import T0, changed

N = MAX_REGEX_INPUT_CHARS
LOOKAHEAD = "(?=(?:[ab][ab]){170})"
AUDITED_SLOW_OR_HIDDEN = (
    # Q-19: unbounded pair followed by fixed groups and lookaheads.
    "^[ab]*[ab]*" + LOOKAHEAD * 11 + "c$",
    "^[ab]*[ab]*" + LOOKAHEAD * 3 + "c$",
    "^[ab]*[ab]*(?:[ab][ab]){170}c$",
    "^.*.*(?:..){170}c$",
    # Q-23 and Q-24: quantifiers behind an inline comment or the verbose flag.
    "(?#[)a*a*a*a*b]",
    "(?x)#[\na*a*a*a*b]",
    "(?#[)(a+)+b]",
    "(?#[)a*a*a*b",
    "(?#[)a",
    # Q-25: bounded repetitions of capturing groups.
    "(a){0,24}(a){0,24}(a){0,24}x",
    "((a)){0,24}((a)){0,24}((a)){0,24}x",
    "(((a))){0,24}(((a))){0,24}(((a))){0,24}x",
    "(?i)(a){0,24}(a){0,24}(a){0,24}x",
    # Q-25, second audit: a fixed count after an unbounded quantifier.
    "a*(a){1365}b",
    "a*(?:aa){600}b",
    "a*(?:a{40}){34}b",
    ".*(?:[0-9a-f]{2}){32}$",
    "a*a?a{1300}b",
    r"\w+(?:\w\w){16}@",
    ".*[0-9a-f]{64}$",
    "a*a{1365}b",
)
ORDINARY = (
    "^[a-z0-9-]{1,64}$",
    "^order-[0-9]{1,12}$",
    "^(BR|US)[0-9]{5}$",
    "^approved$",
    r"^v[0-9]{1,9}\.[0-9]{1,9}$",
    r"^[A-Z]{3}-\d{4}$",
    "^order-.{0,200}$",
    "^(?:red|green|blue)$",
    "colou?r",
    r"^\d{4}-\d{2}-\d{2}T",
    "(?i)^channel-[ab]$",
    r"^(\d{1,3}\.){3}\d{1,3}$",
)
REJECTED_OUTRIGHT = {
    "a(?#note)b": "comment",
    "(?x)a b": "verbose",
    "(?x: a b )": "verbose",
    r"(a)\1": "backreference",
    "(?P<x>a)(?P=x)": "backreference",
    "(a)(?(1)b|c)": "conditional",
    "a(?=b)": "look",
    "a(?!b)": "look",
    "(?<=a)b": "look",
    "(?<!a)b": "look",
    "^(ab)*$": "repetition",
    "^(a|b)+$": "repetition",
    "^(?:ab)?c$": "repetition",
    "^(a){1,3}$": "repetition",
    "^(a+)+$": "repetition",
    "^(?:ab){2,}$": "repetition",
}
DOCUMENTED_REWRITES = (
    ("error.*timeout", "^.{0,100}error.{0,40}timeout"),
    ("^[a-z]+-[0-9]+$", "^[a-z]{1,32}-[0-9]{1,12}$"),
    (r"(\w+\s?)+$", r"^[\w\s]{1,200}$"),
)
def nested(opener: str, depth: int, body: str = "a") -> str:
    return opener * depth + body + ")" * depth


def one_wrappers(depth: int) -> str:
    return "(?:" * depth + "a" + "){1}" * depth


WORST_ACCEPTED = (
    # Each pattern sits at the edge of the budget; the shapes are the ones the fuzz audits found slow.
    ("(?:" + one_wrappers(7) + "){60}b", "a" * N),
    ("(?:a|)(?:" + one_wrappers(7) + "){30}$", "a" * (N - 1) + "b"),
    ("(?:" + one_wrappers(4) + "){97}b", "a" * N),
    ("a{0,3}(?:" + one_wrappers(7) + "){14}b", "a" * N),
    ("(?s)a?(?:(?:(?:a){1}){1}){80}[^a-z]", "a" * N),
    ("(?s)(?:a|)(?:(?:(?:a){1}){1}){80}$", "a" * (N - 1) + "b"),
    ("(?i)(?:a|)(?:a|)(?:(?:a{2}){2}){17}\\Z", "a" * (N - 1) + "!"),
    ("(?i)a{0,3}(?:(?:a{2}){2}){16}c", "a" * N),
    ("(?:(a|b){2}){69}c$", ("ab" * N)[:N]),
    ("(?i)b{0,3}[^\\W\\d_]{118}[^a-z]", "A" * N),
    ("a{0,3}" + nested("(?>", 8) + "{11}b", "a" * N),
    (nested("(?>", 8) + "{48}b", "a" * N),
    (nested("(", 8) + "{48}b", "a" * N),
    ("a?" + nested("(", 4) + "{40}b", "a" * N),
    ("a{0,3}((a)){29}b", "a" * N),
    ("a{0,8}(?:" + nested("(", 7) + "){4}b$", "a" * N),
    ("^a{0,36}a{0,36}(?:" + nested("(", 7) + "){153}b$", "a" * N),
    ("^a{0,86}a{0,86}" + nested("(", 8) + "{9}b", "a" * N),
    ("(a|b)(?:(?i:a){2}){69}b", "a" * N),
    ("a?" * 6 + "b", "a" * N),
    ("^" + "a?" * 16 + "b", "a" * N),
    ("^(?:aa|a){15}b", "a" * N),
    ("a{0,8}a{40}b", "a" * N),
    ("a{0,3}a{118}b", "a" * N),
    ("a?a{242}b", "a" * N),
    ("a{487}b", "a" * N),
    ("(?:ab){162}c", ("ab" * N)[:N]),
    ("^a{0,999}a{900}b", "a" * N),
    ("(?i)^[^\\W\\d_]{0,999}\u00e9{900}b", "\u00e9" * N),
    (r"^\w{1,64}\s{0,30}\w{0,5}x", "a" * N),
)
TIME_LIMIT_SECONDS = 0.5

def when_regex(pattern: Any) -> dict[str, Any]:
    return changed(T0 + ["when"], {"path": "$.a", "regex": pattern})


def loader_error(pattern: Any) -> str:
    try:
        validate_config(when_regex(pattern), {})
    except ConfigurationError as error:
        return str(error)
    return ""


class TestCostModelThroughTheLoader(unittest.TestCase):
    def test_every_audited_slow_or_hidden_pattern_is_rejected(self) -> None:
        for pattern in AUDITED_SLOW_OR_HIDDEN:
            with self.subTest(pattern[:40]):
                self.assertIn("when.regex", loader_error(pattern))

    def test_ordinary_patterns_load(self) -> None:
        for pattern in ORDINARY:
            with self.subTest(pattern):
                self.assertEqual(loader_error(pattern), "")

    def test_constructs_rejected_outright_name_their_reason(self) -> None:
        for pattern, reason in REJECTED_OUTRIGHT.items():
            with self.subTest(pattern):
                self.assertIn(reason, loader_error(pattern))

    def test_error_message_names_the_reason_and_the_rewrite(self) -> None:
        unanchored = loader_error("[a-z]+@")
        self.assertIn("targets[0].when.regex", unanchored)
        self.assertIn("cost", unanchored)
        self.assertIn("anchor the pattern", unanchored)
        self.assertIn("bound each quantifier", unanchored)
        self.assertIn("bound each quantifier", loader_error("^(ab)*$"))
        self.assertIn("bound each quantifier", loader_error("("))

    def test_documented_rejections_and_their_rewrites_behave_as_the_docs_say(self) -> None:
        for rejected, rewrite in DOCUMENTED_REWRITES:
            with self.subTest(rejected):
                self.assertNotEqual(loader_error(rejected), "")
                self.assertEqual(loader_error(rewrite), "")

    def test_fixed_repetition_may_wrap_groups_and_alternations(self) -> None:
        for pattern in ("^(?:ab){3}$", "^(a|bc){4}$", "^(?:[0-9a-f]{2}){16}$", "^((a)(b)){2}$", "^(?>ab){2}$"):
            with self.subTest(pattern):
                self.assertEqual(loader_error(pattern), "")


class TestCostArithmetic(unittest.TestCase):
    def test_anchor_holds_only_at_top_level_with_one_alternative_and_no_multiline(self) -> None:
        self.assertTrue(is_safe_regex("^a.{0,400}$"))
        self.assertTrue(is_safe_regex(r"\Aa.{0,400}$"))
        for pattern in ("a.{0,400}$", "(?m)^a.{0,400}$", "^a.{0,400}$|b", "(^a.{0,400}$)", "(?:^|x)a.{0,400}$", "(?m:^a.{0,400}$)", "$^a.{0,400}"):
            with self.subTest(pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_unbounded_quantifier_never_fits_a_value_of_this_length(self) -> None:
        self.assertGreater(N * N, REGEX_COST_BUDGET)
        for pattern in ("^order-.*$", "^a+$", "^a{2,}$", "^a*?b", "^a*+b"):
            self.assertIn("cost", loader_error(pattern), pattern)
        self.assertTrue(is_safe_regex("^order-.{0,200}$"))
        self.assertFalse(is_safe_regex("order-.*$"))
        self.assertFalse(is_safe_regex("^a*b*$"))
        self.assertFalse(is_safe_regex("^a+?b+?$"))
        self.assertFalse(is_safe_regex("^a*+b*+$"))

    def test_fixed_repetition_multiplies_length_and_raises_choices(self) -> None:
        self.assertTrue(is_safe_regex("^a{0,999}a{900}b"))
        self.assertFalse(is_safe_regex("^a{0,999}a{1100}b"))
        self.assertTrue(is_safe_regex("^(?:ba?){14}c"))
        self.assertFalse(is_safe_regex("^(?:ba?){16}c"))
        self.assertTrue(is_safe_regex("^(?:aa|a){14}b"))
        self.assertFalse(is_safe_regex("^(?:aa|a){16}b"))

    def test_capturing_and_atomic_groups_cost_one_step_each_time_they_are_entered(self) -> None:
        self.assertTrue(is_safe_regex("a{0,3}(a){30}b"))
        self.assertFalse(is_safe_regex("a{0,3}((((a)))){30}b"))
        self.assertFalse(is_safe_regex("a{0,3}(?>(?>(?>(?>a)))){30}b"))
        self.assertFalse(is_safe_regex("^a*" + "(" * 100 + "a" + ")" * 100 + "{780}b"))

    def test_fixed_repetition_of_a_body_that_can_be_empty_is_rejected(self) -> None:
        for pattern in ("(?:(?:){1000}){1000}b", "^(?:a?){19}b", "(?:()){4800}c", r"(?:\B){4800}c", "(?:(?:a{0}){60}){60}b", "^(?:a|){3}$"):
            with self.subTest(pattern):
                self.assertIn("empty", loader_error(pattern))
        self.assertTrue(is_safe_regex("^(?:a|){1}$"))

    def test_huge_counts_do_not_hang_or_crash_the_analyser(self) -> None:
        started = time.perf_counter()
        for pattern in ("(?:a|b){4000000000}", "^(?:(?:a?){999999}){999999}$", "a{99999999999}"):
            self.assertFalse(is_safe_regex(pattern), pattern)
        self.assertTrue(is_safe_regex("^a{5000,}$"))
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_budget_is_never_above_the_decided_starting_point(self) -> None:
        self.assertLessEqual(REGEX_COST_BUDGET, 20_000_000)

    def test_budget_was_lowered_by_measurement(self) -> None:
        self.assertLessEqual(REGEX_COST_BUDGET, 2_000_000)

    def test_analyser_exception_is_a_configuration_error(self) -> None:
        with mock.patch("distributor.domain.regex_safety._search_cost", side_effect=RecursionError("deep")):
            self.assertIsNotNone(regex_rejection("abc"))
            self.assertIn("when.regex", loader_error("abc"))

    def test_non_text_and_oversized_patterns_are_rejected(self) -> None:
        for pattern in (7, None, ["a"], "a" * 257):
            self.assertIsNotNone(regex_rejection(pattern))
        self.assertIsNone(regex_rejection("a" * 256))


class TestAcceptedWorstCasesAreFast(unittest.TestCase):
    def test_accepted_worst_case_patterns_run_under_the_limit_on_the_largest_value(self) -> None:
        self.assertGreaterEqual(len(WORST_ACCEPTED), 25)
        for pattern, value in WORST_ACCEPTED:
            with self.subTest(pattern[:40]):
                self.assertEqual(len(value), N)
                self.assertEqual(loader_error(pattern), "")
                started = time.perf_counter()
                matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": value}})
                self.assertLess(time.perf_counter() - started, TIME_LIMIT_SECONDS)


ONE_WRAPPERS_28 = "(?:a|)(?:" + one_wrappers(28) + "){2400}$"
FUZZ_ZERO_WIDTH_REPETITIONS = (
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
    # Variable counts and nested combinations of the same family.
    r"^(?:\b){2,5}a$",
    "^(?:^)*a$",
    "^(?:){0,9}a$",
    "^(?:a|){2}$",
    "^(?:(?:a{0}){1}){2}b$",
    r"^(?:(?:\b|)){3}a$",
)
FUZZ_DEEP_GROUPS = (
    "a{0,8}(?:" + nested("(", 110) + "){500}b$",
    "a{0,8}(?:" + nested("(", 30) + "){500}b$",
    "^a{0,36}a{0,36}(?:" + nested("(", 110) + "){4000}b$",
    "(?:" + nested("(", 110) + "){2000}b",
    "a{0,4}(?:" + nested("(", 30) + "){500}b$",
    "a{0,3}" + nested("(", 100) + "{1200}b",
    "a{0,3}" + nested("(", 30) + "{1200}b",
    "a{0,3}" + nested("(?>", 30) + "{780}b",
    "a{0,3}" + nested("(", 50) + "{780}b",
    "a{0,3}" + nested("(?>", 50) + "{600}b",
    "a{0,3}" + nested("(?>", 16) + "{1200}b",
    # Depth alone is enough, whatever the cost.
    "^" + nested("(", 30) + "$",
    "^" + nested("(", 100) + "$",
    "^" + nested("(?:", 30) + "$",
    "^" + nested("(?>", 30) + "$",
    "^" + nested("(", 9) + "$",
    "^" + nested("(?:", 9) + "$",
    "^" + nested("(?>", 9) + "$",
    "^(?:(?>((?:(?>((?:(?>(a))))))))))$",
)
FUZZ_ONE_WRAPPERS = (
    ONE_WRAPPERS_28,
    "(?s)(?:a|)(?:(?:(?:a){1}){1}){2400}$",
    "(?s)a?(?:(?:(?:a){1}){1}){1365}[^a-z]",
)
TASK_ORDINARY = ("^[a-z0-9-]{1,64}$", "^order-[0-9]{1,12}$", "^(BR|US)[0-9]{5}$", "^approved$", r"^[A-Z]{3}-\d{4}$")


class TestFuzzAuditThroughTheLoader(unittest.TestCase):
    def test_repetition_of_a_body_that_can_be_empty_is_rejected(self) -> None:
        for pattern in FUZZ_ZERO_WIDTH_REPETITIONS:
            with self.subTest(pattern[:40]):
                self.assertIn("when.regex", loader_error(pattern))

    def test_groups_nested_deeper_than_eight_levels_are_rejected(self) -> None:
        for pattern in FUZZ_DEEP_GROUPS:
            with self.subTest(pattern[:40]):
                self.assertIn("when.regex", loader_error(pattern))
        self.assertIn("nested", loader_error("^" + nested("(?:", 9) + "$"))
        for opener in ("(", "(?:", "(?>"):
            self.assertEqual(loader_error("^" + nested(opener, 8) + "$"), "", opener)

    def test_one_count_wrappers_under_a_large_fixed_count_are_rejected(self) -> None:
        for pattern in FUZZ_ONE_WRAPPERS:
            with self.subTest(pattern[:40]):
                self.assertIn("when.regex", loader_error(pattern))

    def test_ordinary_patterns_of_the_audit_still_load(self) -> None:
        for pattern in TASK_ORDINARY:
            with self.subTest(pattern):
                self.assertEqual(loader_error(pattern), "")

    def test_every_group_entry_and_every_iteration_of_a_group_body_costs_one_step(self) -> None:
        budget = REGEX_COST_BUDGET
        plain = budget // N - 2
        self.assertTrue(is_safe_regex("a{%d}b" % plain))
        self.assertFalse(is_safe_regex("a{%d}b" % (plain + 2)))
        self.assertTrue(is_safe_regex("(a){%d}b" % (plain // 3)))
        self.assertFalse(is_safe_regex("(a){%d}b" % (plain // 3 + 2)))
        self.assertTrue(is_safe_regex("(?:(?:a){1}){%d}b" % (plain // 2)))
        self.assertFalse(is_safe_regex("(?:(?:a){1}){%d}b" % (plain // 2 + 2)))
        self.assertTrue(is_safe_regex("((a){1}){%d}b" % (plain // 5)))
        self.assertFalse(is_safe_regex("((a){1}){%d}b" % (plain // 5 + 2)))

    def test_without_the_standard_library_parser_every_pattern_is_a_configuration_error(self) -> None:
        with mock.patch("distributor.domain.regex_safety._regex_parser", None):
            for pattern in TASK_ORDINARY:
                self.assertIn("parser", loader_error(pattern))

    def test_parser_is_taken_only_from_the_re_module_attribute(self) -> None:
        import distributor.domain.regex_safety as module

        with open(module.__file__, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn('getattr(re, "_parser", None)', source)
        for forbidden in ("sre_parse", "importlib", "__import__"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
