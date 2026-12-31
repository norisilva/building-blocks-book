"""Tests that `python -m runtime.up` reports a user error in one line with exit code 2, never a traceback."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runtime import up
from runtime.environment import EnvironmentError as StackError

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestEntryPoint(unittest.TestCase):
    def test_missing_decision_file_is_one_line_and_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "absent.json"
            res = subprocess.run(
                [sys.executable, "-m", "runtime.up", "--decision", str(missing)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
        output = res.stdout + res.stderr
        self.assertEqual(res.returncode, 2, output)
        self.assertNotIn("Traceback", output)
        lines = res.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertTrue(lines[0].startswith("runtime.up: error: decision file does not exist"), lines[0])

    def test_environment_error_is_reported_on_stderr_with_exit_2(self) -> None:
        stderr = io.StringIO()
        with mock.patch.object(up, "main", side_effect=StackError("port 8080 is busy")):
            with contextlib.redirect_stderr(stderr):
                code = up.run_from_command_line(["--free-ports"])
        self.assertEqual(code, 2)
        self.assertEqual(stderr.getvalue(), "runtime.up: error: port 8080 is busy\n")

    def test_success_exit_code_is_passed_through(self) -> None:
        with mock.patch.object(up, "main", return_value=0) as fake:
            self.assertEqual(up.run_from_command_line(["--free-ports"]), 0)
        fake.assert_called_once_with(["--free-ports"])

    def test_main_still_raises_for_callers_that_report_the_error_themselves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(StackError, "decision file does not exist"):
                up.main(["--decision", str(Path(tmp) / "absent.json")])


if __name__ == "__main__":
    unittest.main()
