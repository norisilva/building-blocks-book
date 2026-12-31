"""The command line runs the verification in a child process under a time limit."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from tests.fixtures import CONFIG_SCHEMA, make_valid_block
from verifier.__main__ import main

VERIFIER_ROOT = Path(__file__).resolve().parents[1]
REAL_BLOCKS = VERIFIER_ROOT.parents[1] / "blocks"
SHORT_TIMEOUT = 2
MESSAGE = "verification timed out after 2 s: a schema pattern, example or source file is too expensive to verify"
OVERLAP = "a" * 45 + "!"

# Patterns the static refusal accepts and the regex engine cannot finish on the paired value (re-audit Q-16).
HANGING = (
    ("^(a|aa)*$", OVERLAP),
    ("^(a|ab?)*$", OVERLAP),
    ("^(x|xy?|x)*$", "x" * 45 + "!"),
    ("^(\\.|[^x])*$", "." * 45 + "x"),
    ("^(a|b|ab)*$", "ab" * 30 + "!"),
    ("(?i)^(a[A-Z]+)+$", OVERLAP),
    ("^(?i:(a[A-Z]+)+)$", OVERLAP),
    ("^(a?){16}(a?){16}a{32}$", "a" * 32),
    ("^" + "(?:a{1,4}){4}" * 6 + "$", "a" * 60 + "!"),
    ("^a*a*a*b$", "a" * 4096),
)


def block_with_pattern(root: Path, pattern: str, value: str) -> None:
    config = json.loads(json.dumps(CONFIG_SCHEMA))
    config["properties"]["zz"] = {"type": "string", "pattern": pattern}
    make_valid_block(root, files={
        "contracts/config.schema.json": json.dumps(config),
        "examples/minimal.config.json": json.dumps({"port": 8080, "zz": value}),
    })


def run_cli(*args: str) -> tuple[int, str, str, float]:
    env = dict(os.environ, PYTHONPATH=str(VERIFIER_ROOT))
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "verifier", *args], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120
    )
    return done.returncode, done.stdout, done.stderr, time.monotonic() - started


def run_on_pattern(case: tuple[str, str]) -> tuple[int, str, str, float]:
    with tempfile.TemporaryDirectory() as tmp:
        block_with_pattern(Path(tmp), *case)
        return run_cli("--blocks-dir", tmp, "--timeout", str(SHORT_TIMEOUT))


class TestHangingPatternIsCutByTheTimeLimit(unittest.TestCase):
    def test_each_pattern_of_the_re_audit_times_out(self) -> None:
        # The pipes of the command only close when no process of the run is alive, so a
        # bounded elapsed time also shows that the child was killed.
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run_on_pattern, HANGING))
        for (pattern, _), (code, out, err, elapsed) in zip(HANGING, results):
            with self.subTest(pattern=pattern[:30]):
                self.assertEqual((code, out.strip(), err), (1, MESSAGE, ""))
                self.assertLess(elapsed, 60)

    def test_json_report_of_a_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            block_with_pattern(Path(tmp), *HANGING[0])
            code, out, _, _ = run_cli("--blocks-dir", tmp, "--timeout", str(SHORT_TIMEOUT), "--json")
        report = json.loads(out)
        self.assertEqual((code, report["ok"], report["error"]), (1, False, MESSAGE))

    def test_child_process_is_dead_after_the_timeout(self) -> None:
        started: list[subprocess.Popen] = []

        class Recording(subprocess.Popen):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                started.append(self)

        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            block_with_pattern(Path(tmp), *HANGING[0])
            with mock.patch.object(subprocess, "Popen", Recording), contextlib.redirect_stdout(out):
                code = main(["--blocks-dir", tmp, "--timeout", "2"])
        self.assertEqual((code, out.getvalue().strip()), (1, MESSAGE))
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].poll())


class TestBoundedRunKeepsTheReport(unittest.TestCase):
    def test_real_tree(self) -> None:
        code, out, err, _ = run_cli("--blocks-dir", str(REAL_BLOCKS), "--expect-blocks", "5")
        self.assertEqual((code, out.strip(), err), (0, "5 blocks x 16 rules, 0 violations", ""))

    def test_expect_blocks_through_the_child(self) -> None:
        code, out, _, _ = run_cli("--blocks-dir", str(REAL_BLOCKS), "--expect-blocks", "4")
        self.assertEqual(code, 2)
        self.assertIn("expected 4 blocks, found 5", out)

    def test_violation_text_outside_ascii_is_relayed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            make_valid_block(Path(tmp), files={"sample/domain/m\u00f3dulo.py": "import requests\n"})
            code, out, err, _ = run_cli("--blocks-dir", tmp, "--json")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("sample/domain/m\u00f3dulo.py", [v["file"] for v in json.loads(out)["violations"]])

    def test_timeout_must_be_a_positive_number(self) -> None:
        for value in ("0", "-1", "abc", "nan", "inf"):
            with self.subTest(value=value):
                code, out, err, _ = run_cli("--blocks-dir", str(REAL_BLOCKS), "--timeout", value)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--timeout", err)

    def test_default_limit_is_documented_in_the_help(self) -> None:
        _, out, _, _ = run_cli("--help")
        self.assertIn("--timeout SECONDS", out)
        self.assertIn("120", out)
        self.assertNotIn("--worker", out)


if __name__ == "__main__":
    unittest.main()
