"""Tests for the repository test runner run_tests.py."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import run_tests

PASSING_TEST = (
    "import unittest\n\n\n"
    "class TestSample(unittest.TestCase):\n"
    "    def test_one(self):\n        self.assertTrue(True)\n\n"
    "    def test_two(self):\n        self.assertTrue(True)\n"
)
FAILING_TEST = (
    "import unittest\n\n\n"
    "class TestSample(unittest.TestCase):\n"
    "    def test_broken(self):\n        self.fail('boom-marker')\n"
)
ROOT_LEVEL_SUITES = ("bb", "runtime", "challenge", "docs")


def _add_suite(root: Path, rel: str, body: str | None = PASSING_TEST) -> None:
    tests = root / rel / "tests"
    tests.mkdir(parents=True)
    (tests / "__init__.py").write_text("", encoding="utf-8")
    if body is not None:
        (tests / "test_sample.py").write_text(body, encoding="utf-8")


def _make_repo(root: Path) -> None:
    for rel in ("blocks/alpha", "blocks/beta", "tools/gamma", *ROOT_LEVEL_SUITES):
        _add_suite(root, rel)
    for rel in ROOT_LEVEL_SUITES:
        (root / rel / "__init__.py").write_text("", encoding="utf-8")


def _run(root: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = run_tests.main(root=root)
    return code, out.getvalue()


class TestSuiteDiscovery(unittest.TestCase):
    def test_discovers_every_block_tool_and_root_level_suite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            names = [suite.name for suite in run_tests.discover_suites(root)]
        self.assertEqual(
            names,
            ["blocks/alpha", "blocks/beta", "tools/gamma", "bb", "runtime", "challenge", "docs"],
        )

    def test_new_block_is_picked_up_without_editing_the_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            _add_suite(root, "blocks/auditing")
            names = [suite.name for suite in run_tests.discover_suites(root)]
        self.assertIn("blocks/auditing", names)

    def test_ignores_hidden_and_cache_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            (root / "blocks" / "__pycache__").mkdir()
            (root / "tools" / ".cache").mkdir()
            names = [suite.name for suite in run_tests.discover_suites(root)]
        self.assertNotIn("blocks/__pycache__", names)
        self.assertNotIn("tools/.cache", names)

    def test_real_repository_lists_all_expected_suites(self) -> None:
        names = {suite.name for suite in run_tests.discover_suites(run_tests.ROOT)}
        expected = {
            "blocks/idempotency",
            "blocks/catalog",
            "blocks/ingestion",
            "blocks/distributor",
            "blocks/communication",
            "tools/local-transport",
            "tools/verifier",
            "bb",
            "runtime",
            "challenge",
            "docs",
        }
        self.assertLessEqual(expected, names)


class TestRunnerVerdict(unittest.TestCase):
    def test_all_green_prints_counts_per_suite_and_total(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            code, out = _run(root)
        self.assertEqual(code, 0, out)
        self.assertIn("blocks/alpha ok (2 tests)", out)
        self.assertIn("7 suites, 14 tests, 0 failed", out)

    def test_missing_tests_folder_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            (root / "blocks" / "untested").mkdir()
            code, out = _run(root)
        self.assertEqual(code, 1)
        self.assertIn("blocks/untested FAILED (tests folder missing)", out)

    def test_missing_root_level_suite_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            (root / "runtime" / "tests" / "test_sample.py").unlink()
            (root / "runtime" / "tests" / "__init__.py").unlink()
            (root / "runtime" / "tests").rmdir()
            code, out = _run(root)
        self.assertEqual(code, 1)
        self.assertIn("runtime FAILED (tests folder missing)", out)

    def test_suite_that_runs_zero_tests_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            _add_suite(root, "blocks/empty", body=None)
            code, out = _run(root)
        self.assertEqual(code, 1)
        self.assertIn("blocks/empty FAILED (ran 0 tests)", out)

    def test_failing_suite_fails_and_shows_its_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_repo(root)
            _add_suite(root, "tools/broken", body=FAILING_TEST)
            code, out = _run(root)
        self.assertEqual(code, 1)
        self.assertIn("tools/broken FAILED (1 tests)", out)
        self.assertIn("boom-marker", out)
        self.assertIn("1 failed", out)


if __name__ == "__main__":
    unittest.main()
