"""Tests that bad CLI input yields a one-line message and exit code 2, never a traceback."""

from __future__ import annotations

import contextlib
import io
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bb.__main__ import main
from runtime.environment import EnvironmentError as StackError

REPO_ROOT = Path(__file__).resolve().parents[2]


def _bb(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "bb", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TestFriendlyErrors(unittest.TestCase):
    def _assert_usage_error(self, res: subprocess.CompletedProcess[str], fragment: str) -> None:
        output = res.stdout + res.stderr
        self.assertEqual(res.returncode, 2, output)
        self.assertNotIn("Traceback", output)
        self.assertIn(fragment, res.stderr)

    def _assert_one_line(self, res: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)
        self.assertEqual(res.stdout, "")

    def test_scaffold_rejects_invalid_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = _bb("scaffold", "Bad_Name", "--blocks-dir", tmp)
            self._assert_usage_error(res, "Block name")
            self._assert_one_line(res)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_scaffold_rejects_existing_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "auditing").mkdir()
            res = _bb("scaffold", "auditing", "--blocks-dir", tmp)
            self._assert_usage_error(res, "already exists")
            self._assert_one_line(res)

    def test_scaffold_rejects_missing_blocks_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = _bb("scaffold", "auditing", "--blocks-dir", str(Path(tmp) / "absent"))
            self._assert_usage_error(res, "does not exist")
            self._assert_one_line(res)

    def test_discover_rejects_unknown_shape(self) -> None:
        self._assert_usage_error(_bb("discover", "--shape", "nope"), "invalid choice")

    def test_discover_rejects_unknown_locale(self) -> None:
        self._assert_usage_error(_bb("discover", "--locale", "xx"), "invalid choice")

    def test_discover_accepts_both_locales(self) -> None:
        for locale in ("en", "pt-BR"):
            res = _bb("discover", "--locale", locale, "--shape", "network-service")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(json.loads(res.stdout))

    def test_validate_rejects_missing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = _bb("validate", str(Path(tmp) / "absent"))
            self._assert_usage_error(res, "does not exist")
            self._assert_one_line(res)

    def test_validate_rejects_directory_without_known_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = _bb("validate", tmp)
            self._assert_usage_error(res, "no block configuration")
            self._assert_one_line(res)

    def test_validate_reports_invalid_config_in_one_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "idempotency.json").write_text('{"unknown_key": 1}', encoding="utf-8")
            res = _bb("validate", tmp)
            output = res.stdout + res.stderr
            self.assertEqual(res.returncode, 1, output)
            self.assertNotIn("Traceback", output)
            self.assertIn("idempotency.json invalid", output)
            self.assertEqual(len(output.strip().splitlines()), 1, output)

    def test_init_product_rejects_a_target_that_is_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            occupied = Path(tmp) / "afile"
            occupied.write_text("not a directory", encoding="utf-8")
            for target in (occupied, occupied / "sub"):
                with self.subTest(target=target.name):
                    res = _bb("init-product", "shop", "--dir", str(target))
                    self._assert_usage_error(res, "cannot write the product")
                    self._assert_one_line(res)
            self.assertEqual(occupied.read_text(encoding="utf-8"), "not a directory")


class TestUpErrors(unittest.TestCase):
    """`bb up` with input that cannot work stops before or during startup with exit code 2 and no traceback."""

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        cls.product = cls.tmp / "shop"
        created = _bb("init-product", "shop", "--dir", str(cls.product))
        assert created.returncode == 0, created.stderr

    def _assert_up_fails(self, *args: str, fragment: str) -> subprocess.CompletedProcess[str]:
        res = _bb("up", "--dir", str(self.product), "--free-ports", *args)
        output = res.stdout + res.stderr
        self.assertEqual(res.returncode, 2, output)
        self.assertNotIn("Traceback", output)
        self.assertTrue(res.stderr.startswith("bb: error: "), res.stderr)
        self.assertIn(fragment, res.stderr)
        return res

    def test_missing_decision_file(self) -> None:
        res = self._assert_up_fails("--decision", str(self.tmp / "missing-decision.py"), fragment="decision file does not exist")
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)

    def test_decision_that_is_a_directory(self) -> None:
        self._assert_up_fails("--decision", str(self.tmp), fragment="decision file does not exist")

    def test_unreachable_external_transport(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            closed_port = probe.getsockname()[1]
        res = self._assert_up_fails("--transport-url", f"http://127.0.0.1:{closed_port}", fragment="transport")
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)

    def test_unreadable_block_configuration(self) -> None:
        broken = self.tmp / "broken"
        self.assertEqual(_bb("init-product", "shop", "--dir", str(broken)).returncode, 0)
        (broken / "config/distributor.json").write_text("{not json", encoding="utf-8")
        res = _bb("up", "--dir", str(broken), "--free-ports", "--transport-url", "http://127.0.0.1:9")
        output = res.stdout + res.stderr
        self.assertEqual(res.returncode, 2, output)
        self.assertNotIn("Traceback", output)
        self.assertIn("distributor.json", res.stderr)

    def test_startup_failure_keeps_the_child_log_tail(self) -> None:
        failure = StackError("product did not become ready\nboom-marker: cannot start")
        stderr = io.StringIO()
        with mock.patch("runtime.up.main", side_effect=failure), contextlib.redirect_stderr(stderr):
            code = main(["up", "--dir", str(self.product)])
        self.assertEqual(code, 2)
        self.assertEqual(stderr.getvalue(), "bb: error: product did not become ready\nboom-marker: cannot start\n")

    def test_operating_system_error_while_starting(self) -> None:
        stderr = io.StringIO()
        with mock.patch("runtime.up.main", side_effect=PermissionError(13, "Access is denied")), contextlib.redirect_stderr(stderr):
            code = main(["up", "--dir", str(self.product)])
        self.assertEqual(code, 2)
        self.assertIn("bb: error: cannot start the stack:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
