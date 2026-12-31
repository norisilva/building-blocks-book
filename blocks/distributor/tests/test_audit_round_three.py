"""Regressions of the third audit round: regex cost budget, non-finite numbers and surviving mutants."""

from __future__ import annotations

import copy
import itertools
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from distributor.application.worker import DistributorWorker
from distributor.config.loader import ConfigurationError, load_config, validate_config
from distributor.domain.projection import matches_specification
from distributor.domain.regex_safety import MAX_REGEX_INPUT_CHARS, is_safe_regex
from distributor.domain.resilience import ExponentialBackoff, ResilienceStateMachine, build_backoff
from tests.json_schema import is_valid
from tests.test_config_contract import SCHEMA, T0, base_config, changed, loader_accepts
from tests.test_worker_resilience import FakeClock, ScriptedTransport, SilentLogger, message

HIDDEN_BY_COMMENT = (
    "(?#[)a*a*a*a*b]",
    "(?x)#[\na*a*a*a*b]",
    "(?#[)(a+)+b]",
    "(?#[)a*a*a*b",
    "(?#[)a",
    "(?x)a b",
    "(?x: a* a* b )",
    "a(?#note)b",
)
SLOW_BOUNDED_GROUPS = (
    "(a){0,24}(a){0,24}(a){0,24}x",
    "((a)){0,24}((a)){0,24}((a)){0,24}x",
    "(((a))){0,24}(((a))){0,24}(((a))){0,24}x",
    "(?i)(a){0,24}(a){0,24}(a){0,24}x",
)
FAST_ACCEPTED = (
    ("^.{0,400}=x", "a"),
    ("a{0,6}a?a?b", "a"),
    ("(abc){90}x", "abc"),
    ("(a){160}x", "a"),
    ("^(?:ab){300}(?:ab){300}x", "ab"),
    ("(a){24}(a){24}x", "a"),
    ("a{0,5}a{0,5}x", "a"),
    (r"^\w{1,900}\w{700}x", "a"),
    ("(?:ab){75}c|(?:ab){75}d", "ab"),
)
TIME_LIMIT_SECONDS = 1.0
PIECES = ("a*", "(a){0,24}", "((a)){0,9}", "a?", "(?:ab)+", "x", "a{0,24}", "(a)?")


def when_regex(pattern: Any) -> dict[str, Any]:
    return changed(T0 + ["when"], {"path": "$.a", "regex": pattern})


def seconds_to_search(pattern: str, unit: str) -> float:
    text = (unit * MAX_REGEX_INPUT_CHARS)[:MAX_REGEX_INPUT_CHARS]
    started = time.perf_counter()
    matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": text}})
    return time.perf_counter() - started


class TestRegexTreeAnalysis(unittest.TestCase):
    def test_inline_comment_and_verbose_flag_are_rejected_outright(self) -> None:
        for pattern in HIDDEN_BY_COMMENT:
            with self.subTest(pattern):
                self.assertFalse(is_safe_regex(pattern))
                self.assertFalse(loader_accepts(when_regex(pattern)))

    def test_comment_or_verbose_prefix_never_turns_a_rejected_pattern_into_an_accepted_one(self) -> None:
        for pieces in itertools.product(PIECES, repeat=3):
            body = "".join(pieces)
            for pattern in ("(?#[)" + body, "(?#[)" + body + "]", "(?x)#[\n" + body, "(?x)#[\n" + body + "]"):
                self.assertFalse(is_safe_regex(pattern), pattern)

    def test_escaped_backslash_before_a_digit_is_not_a_backreference(self) -> None:
        self.assertTrue(is_safe_regex(r"^a\\1$"))
        self.assertTrue(loader_accepts(when_regex(r"^a\\1$")))
        self.assertFalse(is_safe_regex(r"(a)\1"))
        self.assertFalse(is_safe_regex(r"(a)(?(1)b|c)"))

    def test_pattern_the_parser_cannot_handle_is_a_configuration_error(self) -> None:
        for pattern in ("(?#[", "(" * 200, "(?P<n>a)(?P<n>b)", "a{5,2}", "[z-a]", "(?z)a", "\\", 7, None, ["a"]):
            with self.subTest(repr(pattern)[:20]):
                with self.assertRaises(ConfigurationError):
                    validate_config(when_regex(pattern), {})

    def test_analyser_failure_is_a_rejection_and_not_a_traceback(self) -> None:
        with mock.patch("distributor.domain.regex_safety._search_cost", side_effect=RuntimeError("boom")):
            self.assertFalse(is_safe_regex("abc"))


class TestRegexCostBudget(unittest.TestCase):
    def test_bounded_repetitions_of_capturing_groups_over_the_budget_are_rejected(self) -> None:
        for pattern in SLOW_BOUNDED_GROUPS:
            with self.subTest(pattern):
                self.assertFalse(is_safe_regex(pattern))
                self.assertFalse(loader_accepts(when_regex(pattern)))

    def test_accepted_patterns_at_the_edge_of_the_budget_are_fast_on_the_largest_value(self) -> None:
        for pattern, unit in FAST_ACCEPTED:
            with self.subTest(pattern):
                self.assertTrue(is_safe_regex(pattern))
                self.assertLess(seconds_to_search(pattern, unit), TIME_LIMIT_SECONDS)

    def test_every_accepted_combination_of_costly_pieces_is_fast(self) -> None:
        accepted = 0
        for anchor in ("", "^"):
            for pieces in itertools.product(PIECES, repeat=3):
                pattern = anchor + "".join(pieces) + "y"
                if not is_safe_regex(pattern):
                    continue
                accepted += 1
                for unit in ("a", "ab"):
                    self.assertLess(seconds_to_search(pattern, unit), TIME_LIMIT_SECONDS, pattern)
        self.assertGreater(accepted, 30)


class TestNonFiniteNumbers(unittest.TestCase):
    def test_non_finite_operand_is_rejected_by_loader_and_schema(self) -> None:
        for operator in ("gt", "gte", "lt", "lte"):
            for value in (float("nan"), float("inf"), float("-inf")):
                config = changed(T0 + ["when"], {"path": "$.amount", operator: value})
                with self.subTest(operator=operator, value=value):
                    self.assertFalse(is_valid(config, SCHEMA))
                    self.assertFalse(loader_accepts(config))

    def test_finite_operand_is_still_accepted_by_both(self) -> None:
        config = changed(T0 + ["when"], {"path": "$.amount", "gt": 0.5})
        self.assertTrue(is_valid(config, SCHEMA))
        self.assertTrue(loader_accepts(config))

    def test_config_file_with_a_non_finite_literal_is_unreadable(self) -> None:
        for literal in ("NaN", "Infinity", "-Infinity"):
            text = json.dumps(changed(T0 + ["when"], {"path": "$.amount", "eq": 0})).replace('"eq": 0', f'"eq": {literal}')
            self.assertIn(literal, text)
            with self.subTest(literal), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "config.json"
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ConfigurationError):
                    load_config(path, {})


def worker_config(policy: str | None) -> dict[str, Any]:
    raw = copy.deepcopy(base_config())
    raw["resilience"] = {"initial_pause_seconds": 1, "max_pause_seconds": 60}
    if policy is not None:
        raw["targets"][0]["on_no_subscriber"] = policy
    return validate_config(raw, {})


class NoSubscriberTransport(ScriptedTransport):
    def publish(self, topic: str, event: dict) -> int | None:
        super().publish(topic, event)
        return 0


class TestNoSubscriberPolicy(unittest.TestCase):
    def run_once(self, policy: str | None):
        transport = NoSubscriberTransport({"orders.decided": [message("r1"), message("r2")]})
        clock = FakeClock()
        state = ResilienceStateMachine(ExponentialBackoff(1, 60))
        worker = DistributorWorker(
            worker_config(policy), transport, state, SilentLogger(), sleep_fn=clock.sleep, monotonic=clock.monotonic
        )
        worker.poll_once()
        return transport, state.snapshot()["counters"]

    def test_reject_returns_the_batch_with_delay_and_acks_nothing(self) -> None:
        for policy in ("reject", None):
            with self.subTest(policy=policy):
                transport, counters = self.run_once(policy)
                self.assertEqual(transport.acked, [])
                self.assertEqual(transport.rejected, [])
                self.assertEqual(transport.delayed, [(["r1", "r2"], 1)])
                self.assertEqual(len(transport.published), 1)
                self.assertEqual((counters["no_subscriber"], counters["published"], counters["nacked"]), (1, 0, 2))

    def test_continue_acks_every_message_and_delays_nothing(self) -> None:
        transport, counters = self.run_once("continue")
        self.assertEqual(transport.acked, ["r1", "r2"])
        self.assertEqual(transport.rejected, [])
        self.assertEqual(transport.delayed, [])
        self.assertEqual((counters["no_subscriber"], counters["published"], counters["acked"]), (2, 2, 2))
        self.assertEqual(counters["dead_lettered"], 0)


class TestBackoffSelection(unittest.TestCase):
    def test_exponential_is_exact_and_never_draws_a_random_number(self) -> None:
        with mock.patch("distributor.domain.resilience.random.uniform", side_effect=AssertionError("jitter used")):
            backoff = build_backoff("exponential", 2, 60)
            self.assertEqual([backoff.next_delay(attempt) for attempt in (1, 2, 3, 9)], [2, 4, 8, 60])

    def test_exponential_jitter_scales_the_exponential_delay_by_the_drawn_factor(self) -> None:
        with mock.patch("distributor.domain.resilience.random.uniform", return_value=0.5) as uniform:
            backoff = build_backoff("exponential_jitter", 2, 60)
            self.assertEqual([backoff.next_delay(attempt) for attempt in (1, 2, 3, 9)], [1, 2, 4, 30])
        uniform.assert_called_with(0.5, 1.0)

    def test_linear_grows_by_the_initial_pause(self) -> None:
        backoff = build_backoff("linear", 2, 60)
        self.assertEqual([backoff.next_delay(attempt) for attempt in (1, 2, 3, 40)], [2, 4, 6, 60])


if __name__ == "__main__":
    unittest.main()
