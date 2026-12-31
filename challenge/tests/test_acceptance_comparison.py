"""Unit tests proving both acceptance scenarios compare the observed content with RULES.md."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHALLENGE_ROOT / "acceptance"))

import expectation  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("acceptance_runner", CHALLENGE_ROOT / "acceptance/__main__.py")
acceptance = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(acceptance)

SCENARIOS = (
    (acceptance.run_happy_path, "complete flow"),
    (acceptance.run_failure_resilience, "distributor stopped and restarted"),
)


class _SilentStack:
    urls = {"local-transport": "http://transport.invalid"}

    def start(self, name: str) -> None:
        """The scenario restarts a process that does not exist here."""

    stop = start


def _expected() -> expectation.Expectation:
    return expectation.build_expectation(acceptance._all_events())


def _faithful() -> expectation.Observed:
    expected = _expected()
    return expectation.Observed(
        analytics=list(expected.analytics),
        accounting=list(expected.accounting),
        dispatches=list(expected.dispatches),
        dead_letters={topic: list(ids) for topic, ids in expected.dead_letters.items()},
    )


def _run(scenario, observed: expectation.Observed) -> str:
    """Runs a scenario whose stack is replaced by the given observation; returns what it printed."""

    @contextlib.contextmanager
    def stack(challenge_dir, decision_file, seed):
        yield _SilentStack()

    output = io.StringIO()
    with (
        mock.patch.object(acceptance, "_stack", stack),
        mock.patch.object(acceptance, "_publish"),
        mock.patch.object(acceptance, "_drain_topic", return_value=[]),
        mock.patch.object(acceptance, "_observe", return_value=observed),
        contextlib.redirect_stdout(output),
    ):
        scenario(CHALLENGE_ROOT / "skeleton", None, 0)
    return output.getvalue()


class TestScenariosCompareContent(unittest.TestCase):
    def _assert_rejected(self, observed: expectation.Observed, difference: str) -> None:
        for scenario, context in SCENARIOS:
            with self.subTest(scenario=context):
                with self.assertRaises(acceptance.AcceptanceFailure) as raised:
                    _run(scenario, observed)
                message = str(raised.exception)
                self.assertTrue(message.startswith(f"{context} - 2 differences from RULES.md - "), message)
                self.assertIn(f"missing {difference}", message)
                self.assertIn(f"unexpected {difference}", message)

    def test_faithful_observation_passes(self) -> None:
        for scenario, context in SCENARIOS:
            with self.subTest(scenario=context):
                self.assertTrue(_run(scenario, _faithful()).startswith("ok - "))

    def test_wrong_reason_in_one_analytics_event_fails(self) -> None:
        observed = _faithful()
        order_id, decision, _ = observed.analytics[0]
        observed.analytics[0] = (order_id, decision, "another reason")
        self._assert_rejected(observed, "analytics event")

    def test_wrong_amount_in_one_accounting_entry_fails(self) -> None:
        observed = _faithful()
        reference, amount = observed.accounting[0]
        observed.accounting[0] = (reference, amount + 1)
        self._assert_rejected(observed, "accounting entry")

    def test_wrong_template_in_one_dispatch_fails(self) -> None:
        observed = _faithful()
        order_id, channel, _ = observed.dispatches[0]
        observed.dispatches[0] = (order_id, channel, "another-template")
        self._assert_rejected(observed, "dispatch")

    def test_wrong_dead_letter_fails(self) -> None:
        observed = _faithful()
        topic = next(iter(observed.dead_letters))
        observed.dead_letters[topic][0] = "another-event"
        self._assert_rejected(observed, f"dead letter id on {topic}")

    def test_same_totals_with_other_content_fail(self) -> None:
        observed = _faithful()
        observed.analytics = [("x", "approved", "within limit")] * len(observed.analytics)
        for scenario, context in SCENARIOS:
            with self.subTest(scenario=context), self.assertRaises(acceptance.AcceptanceFailure):
                _run(scenario, observed)

    def test_failure_is_reported_in_one_line_with_exit_code_one(self) -> None:
        observed = _faithful()
        observed.accounting.pop()
        output = io.StringIO()
        with (
            mock.patch.object(acceptance, "_stack", lambda *_: contextlib.nullcontext(_SilentStack())),
            mock.patch.object(acceptance, "_publish"),
            mock.patch.object(acceptance, "_observe", return_value=observed),
            contextlib.redirect_stdout(output),
        ):
            code = acceptance.main(["--decision", str(CHALLENGE_ROOT / "reference-solution/decision.py")])
        self.assertEqual(code, acceptance.FAILURE_EXIT)
        self.assertRegex(
            output.getvalue(),
            r"^acceptance failed - complete flow - 1 differences from RULES\.md - missing accounting entry .*\n$",
        )


if __name__ == "__main__":
    unittest.main()
