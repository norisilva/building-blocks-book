"""Black-box tests proving the acceptance runner rejects wrong solutions quickly and cleanly."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = CHALLENGE_ROOT.parent
REFERENCE = (CHALLENGE_ROOT / "reference-solution/decision.py").read_text(encoding="utf-8")
REFERENCE_DECISION = CHALLENGE_ROOT / "reference-solution/decision.py"
FAIL_FAST_SECONDS = 20
# A wrong flow is only declared after the acceptance waits out its own drain deadlines (about a minute in
# the worst case), so the bound leaves slack for a loaded machine and stays under the subprocess timeout.
FLOW_SECONDS = 105
SUBPROCESS_TIMEOUT_SECONDS = 120

HEADER = '''from dataclasses import dataclass


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str


'''

WRONG_SOLUTIONS = {
    "inverted": REFERENCE.replace("approved=False", "approved=None").replace("approved=True", "approved=False").replace(
        "approved=None", "approved=True"
    ),
    "approve_all": HEADER + "def decide(order):\n    return Decision(True, 'within limit')\n",
    "wrong_reason": REFERENCE.replace('"zero amount"', '"amount is zero"'),
    "raising": HEADER + "def decide(order):\n    raise RuntimeError('boom')\n",
    "returns_none": HEADER + "def decide(order):\n    return None\n",
    "empty_file": "",
}

OUTSIDE_THE_OLD_PROBE = {
    "wrong_only_above_the_general_limit": REFERENCE.replace(
        "    if amount == 0:",
        '    if amount > 100001 or amount < 0:\n        return Decision(approved=True, reason="within limit")\n'
        "    if amount == 0:",
    ),
    "lookup_table_of_the_nine_boundary_amounts": REFERENCE.replace("def decide(", "def _by_the_rules(") + """

def decide(order: dict) -> Decision:
    if order["amount_cents"] in {0, 1, 12500, 20000, 30000, 50000, 50001, 100000, 100001}:
        return _by_the_rules(order)
    return Decision(approved=True, reason="within limit")
""",
}

PROBE_AWARE_SOLUTIONS = {
    "approves_everything_outside_the_probe": "Decision(True, 'within limit')",
    "wrong_reason_outside_the_probe": "Decision(by_the_rules.approved, 'checked')",
}
PROBE_AWARE = REFERENCE.replace("def decide(", "def _by_the_rules(") + '''

def decide(order: dict) -> Decision:
    by_the_rules = _by_the_rules(order)
    if str(order["order_id"]).startswith("probe-"):
        return by_the_rules
    return ANSWER
'''


def _break_accounting_projection(config_dir: Path) -> None:
    path = config_dir / "distributor.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    accounting = next(target for target in config["targets"] if target["name"] == "accounting")
    accounting["mapping"]["reference"] = "$.origin_channel"
    path.write_text(json.dumps(config), encoding="utf-8")


def _rename_rejection_template(config_dir: Path) -> None:
    (config_dir / "templates/analysis-rejected").rename(config_dir / "templates/analysis-declined")
    path = config_dir / "communication.json"
    path.write_text(path.read_text(encoding="utf-8").replace("analysis-rejected", "analysis-declined"), encoding="utf-8")


BROKEN_CONFIGS = {
    "accounting entry (reference, amount_cents)": _break_accounting_projection,
    "dispatch (order_id, channel, template)": _rename_rejection_template,
}


def _run_acceptance(*args: str, env: dict[str, str] | None = None) -> tuple[subprocess.CompletedProcess[str], float]:
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, str(CHALLENGE_ROOT / "acceptance"), *args],
        cwd=REPO_ROOT,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )
    return result, time.monotonic() - started


class CleanFailureAssertions:
    def _assert_clean_failure(
        self, result: subprocess.CompletedProcess[str], elapsed: float, limit: float = FAIL_FAST_SECONDS
    ) -> str:
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertNotIn("Traceback", output)
        self.assertNotIn("acceptance passed", output)
        self.assertIn("acceptance failed - ", output.splitlines()[0])
        self.assertLess(elapsed, limit, output)
        return output


class TestAcceptanceRejectsWrongSolutions(CleanFailureAssertions, unittest.TestCase):
    def test_wrong_solutions_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name, source in WRONG_SOLUTIONS.items():
                with self.subTest(solution=name):
                    decision = Path(tmp) / f"{name}.py"
                    decision.write_text(source, encoding="utf-8")
                    self._assert_clean_failure(*_run_acceptance("--decision", str(decision)))

    def test_wrong_reason_names_the_order_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            decision = Path(tmp) / "decision.py"
            decision.write_text(WRONG_SOLUTIONS["wrong_reason"], encoding="utf-8")
            output = self._assert_clean_failure(*_run_acceptance("--decision", str(decision)))
        self.assertIn("zero amount", output)
        self.assertIn("amount is zero", output)

    def test_solutions_right_only_on_the_boundary_amounts_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name, source in OUTSIDE_THE_OLD_PROBE.items():
                with self.subTest(solution=name):
                    self.assertNotEqual(source, REFERENCE)
                    decision = Path(tmp) / f"{name}.py"
                    decision.write_text(source, encoding="utf-8")
                    output = self._assert_clean_failure(*_run_acceptance("--decision", str(decision)))
                    self.assertRegex(output, r"order with amount_cents \d+ on channel-[abc] - expected")
                    self.assertRegex(output, r"probe seed \d+")

    def test_invalid_seed_is_a_usage_error(self) -> None:
        result, elapsed = _run_acceptance("--decision", str(REFERENCE_DECISION), env={"CHALLENGE_PROBE_SEED": "abc"})
        output = self._assert_clean_failure(result, elapsed)
        self.assertEqual(result.returncode, 2)
        self.assertIn("CHALLENGE_PROBE_SEED", output)

        huge = "9" * 5000
        attempts = {
            "--seed": _run_acceptance("--decision", str(REFERENCE_DECISION), "--seed", huge),
            "CHALLENGE_PROBE_SEED": _run_acceptance(
                "--decision", str(REFERENCE_DECISION), env={"CHALLENGE_PROBE_SEED": huge}
            ),
        }
        for origin, (result, elapsed) in attempts.items():
            with self.subTest(origin=origin):
                output = self._assert_clean_failure(result, elapsed)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(len(output.strip().splitlines()), 1, output[:300])
                self.assertIn(origin, output)
                self.assertNotIn("Traceback", output)
                self.assertLess(len(output), 400)

    def test_missing_decision_path_is_a_usage_error(self) -> None:
        result, elapsed = _run_acceptance("--decision", str(REPO_ROOT / "no-such-dir/decision.py"))
        output = self._assert_clean_failure(result, elapsed)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(output.strip().splitlines()), 1)
        self.assertIn("decision file not found", output)

    def test_missing_challenge_dir_is_a_usage_error(self) -> None:
        result, elapsed = _run_acceptance("--challenge", str(REPO_ROOT / "no-such-challenge"))
        self._assert_clean_failure(result, elapsed)
        self.assertEqual(result.returncode, 2)

    def test_skeleton_fails_fast_naming_the_product_error(self) -> None:
        output = self._assert_clean_failure(*_run_acceptance())
        self.assertIn("urn:product:error:decision-failed", output)
        self.assertIn("NotImplementedError", output)


class TestAcceptanceRejectsWrongFlows(CleanFailureAssertions, unittest.TestCase):
    """Failures the direct probe of the product cannot see: only the content of the flow shows them."""

    def _assert_flow_failure(self, *args: str) -> str:
        output = self._assert_clean_failure(*_run_acceptance(*args), limit=FLOW_SECONDS)
        self.assertRegex(output, r"^acceptance failed - complete flow - \d+ differences from RULES\.md - ")
        self.assertEqual(len(output.strip().splitlines()), 1, output)
        return output

    def test_solution_right_only_for_the_probe_fails_in_the_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name, answer in PROBE_AWARE_SOLUTIONS.items():
                with self.subTest(solution=name):
                    decision = Path(tmp) / f"{name}.py"
                    decision.write_text(PROBE_AWARE.replace("ANSWER", answer), encoding="utf-8")
                    output = self._assert_flow_failure("--decision", str(decision))
                    self.assertIn("missing analytics event (order_id, decision, reason)", output)

    def test_broken_block_configuration_fails_naming_the_difference(self) -> None:
        for difference, break_config in BROKEN_CONFIGS.items():
            with self.subTest(difference=difference), tempfile.TemporaryDirectory() as tmp:
                challenge = Path(tmp) / "challenge"
                shutil.copytree(CHALLENGE_ROOT / "skeleton", challenge, ignore=shutil.ignore_patterns("__pycache__"))
                break_config(challenge / "config")
                output = self._assert_flow_failure(
                    "--challenge", str(challenge), "--decision", str(REFERENCE_DECISION)
                )
                self.assertIn(f"missing {difference}", output)
                self.assertNotIn("analytics event", output)


class TestAcceptanceAcceptsTheReference(unittest.TestCase):
    def test_reference_solution_passes_with_computed_totals(self) -> None:
        result, _ = _run_acceptance(
            "--decision", str(CHALLENGE_ROOT / "reference-solution/decision.py"), "--with-failures"
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("39 in, 37 decided, 16 accounting, 37 analytics", output)
        self.assertIn("failure isolation and recovery verified", output)
        self.assertIn("acceptance passed", output)

    def test_seed_is_printed_and_can_be_fixed_by_flag_or_environment(self) -> None:
        decision = str(REFERENCE_DECISION)
        drawn, _ = _run_acceptance("--decision", decision)
        by_flag, _ = _run_acceptance("--decision", decision, "--seed", "4242")
        by_env, _ = _run_acceptance("--decision", decision, env={"CHALLENGE_PROBE_SEED": "77"})
        flag_wins, _ = _run_acceptance("--decision", decision, "--seed", "5", env={"CHALLENGE_PROBE_SEED": "77"})
        self.assertRegex(drawn.stdout, r"ok - product probed directly \(\d+ orders, seed \d+\)")
        self.assertIn("orders, seed 4242)", by_flag.stdout)
        self.assertIn("orders, seed 77)", by_env.stdout)
        self.assertIn("orders, seed 5)", flag_wins.stdout)
        for result in (drawn, by_flag, by_env, flag_wins):
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def _load_runner():
    spec = importlib.util.spec_from_file_location("challenge_acceptance_runner", CHALLENGE_ROOT / "acceptance/__main__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _http_error(code: int, problem: str) -> urllib.error.HTTPError:
    body = io.BytesIO(json.dumps({"type": f"https://example.invalid/problems/{problem}"}).encode("utf-8"))
    return urllib.error.HTTPError("http://127.0.0.1:1/v1", code, "Service Unavailable", None, body)


class TestTransportStorageRetry(unittest.TestCase):
    """A transport whose storage is briefly busy is retried; one that stays down still fails the run."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.runner = _load_runner()

    def _call(self, answers: list) -> tuple[object, int]:
        calls = []

        def fake(*args):
            calls.append(args)
            answer = answers[min(len(calls), len(answers)) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(self.runner, "http_json", fake), mock.patch.object(
            self.runner, "STORAGE_RETRY_PAUSE_SECONDS", 0.0
        ):
            try:
                return self.runner._transport_json("GET", "http://127.0.0.1:1/v1"), len(calls)
            except OSError as err:
                return err, len(calls)

    def test_transient_storage_unavailable_is_retried(self) -> None:
        answers = [_http_error(503, "storage-unavailable"), _http_error(503, "storage-unavailable"), {"ok": True}]
        self.assertEqual(self._call(answers), ({"ok": True}, 3))

    def test_storage_that_stays_unavailable_fails_within_the_bound(self) -> None:
        with mock.patch.object(self.runner, "STORAGE_RETRY_SECONDS", 0.05):
            result, calls = self._call([_http_error(503, "storage-unavailable") for _ in range(100000)])
        self.assertIsInstance(result, urllib.error.HTTPError)
        self.assertEqual(result.code, 503)
        self.assertGreater(calls, 1)

    def test_other_errors_are_not_retried(self) -> None:
        for error in (_http_error(503, "unavailable"), _http_error(500, "internal-error"), ConnectionRefusedError()):
            with self.subTest(error=repr(error)):
                result, calls = self._call([error])
                self.assertIs(result, error)
                self.assertEqual(calls, 1)

    def test_unreachable_stack_keeps_its_message_and_exit_code(self) -> None:
        error = _http_error(503, "storage-unavailable")
        captured = io.StringIO()
        with mock.patch.object(self.runner, "run_happy_path", side_effect=error), redirect_stdout(captured):
            code = self.runner.main(["--seed", "1"])
        self.assertEqual(code, self.runner.FAILURE_EXIT)
        self.assertEqual(
            captured.getvalue().strip(),
            "acceptance failed - stack became unreachable - HTTP Error 503: Service Unavailable",
        )


if __name__ == "__main__":
    unittest.main()
