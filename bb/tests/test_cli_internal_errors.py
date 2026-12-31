"""Tests the last-resort net of the CLI: an unexpected exception is one line and exit code 70."""

from __future__ import annotations

import contextlib
import io
import os
import unittest
from unittest import mock

from bb.__main__ import main


def _run_failing_command(environ: dict[str, str], failure: BaseException) -> tuple[object, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with mock.patch("bb.__main__._cmd_test", side_effect=failure):
        with mock.patch.dict(os.environ, environ, clear=True):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(["test"])
    return code, stdout.getvalue(), stderr.getvalue()


class TestInternalErrors(unittest.TestCase):
    def test_unexpected_exception_is_one_line_and_exit_70(self) -> None:
        code, stdout, stderr = _run_failing_command({}, RuntimeError("boom"))
        self.assertEqual(code, 70)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "bb: internal error: RuntimeError: boom\n")

    def test_traceback_is_shown_only_when_bb_debug_is_set(self) -> None:
        code, _stdout, stderr = _run_failing_command({"BB_DEBUG": "1"}, RuntimeError("boom"))
        self.assertEqual(code, 70)
        self.assertIn("Traceback (most recent call last)", stderr)
        self.assertEqual(stderr.strip().splitlines()[-1], "bb: internal error: RuntimeError: boom")

    def test_empty_bb_debug_keeps_the_traceback_hidden(self) -> None:
        _code, _stdout, stderr = _run_failing_command({"BB_DEBUG": ""}, RuntimeError("boom"))
        self.assertNotIn("Traceback", stderr)

    def test_keyboard_interrupt_is_not_swallowed(self) -> None:
        with self.assertRaises(KeyboardInterrupt):
            _run_failing_command({}, KeyboardInterrupt())


if __name__ == "__main__":
    unittest.main()
