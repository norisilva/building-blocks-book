"""Tests for bb scaffold: the generated block is real, tested and verifier-compliant."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bb.product import init_product
from bb.scaffold import SHAPES, scaffold_block

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run(args: list[str], cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=cwd,
        env=dict(os.environ, **env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TestScaffold(unittest.TestCase):
    def test_scaffolded_block_passes_the_verifier_for_every_shape(self) -> None:
        for shape in SHAPES:
            with self.subTest(shape=shape), tempfile.TemporaryDirectory() as tmp:
                scaffold_block("auditing", shape, Path(tmp))
                res = _run(
                    ["-m", "verifier", "--blocks-dir", tmp], REPO_ROOT, PYTHONPATH=str(REPO_ROOT / "tools/verifier")
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn("1 blocks x 16 rules, 0 violations", res.stdout)
                self.assertNotIn("Traceback", res.stderr)

    def test_scaffolded_block_ships_a_passing_suite_with_contract_and_loader_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            block = scaffold_block("auditing", "network-service", Path(tmp))
            self.assertTrue((block / "tests/test_contract.py").is_file())
            self.assertTrue((block / "tests/test_config.py").is_file())
            res = _run(["-m", "unittest", "discover", "-s", "tests", "-t", "."], block)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertRegex(res.stderr, r"Ran [1-9]\d* tests")
            self.assertNotIn("Ran 1 test ", res.stderr)

    def test_scaffolded_block_has_no_unresolved_placeholder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            block = scaffold_block("auditing", "network-service", Path(tmp))
            for path in block.rglob("*"):
                self.assertNotIn("__NAME__", path.name)
                if path.is_file():
                    text = path.read_text(encoding="utf-8")
                    for placeholder in ("__NAME__", "__TITLE__", "__ENV__", "__SHAPE__"):
                        self.assertNotIn(placeholder, text, path)

    def test_init_product_generates_valid_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            init_product(target, "billing")
            res = _run(["-m", "bb", "validate", str(target / "config")], REPO_ROOT)
            self.assertEqual(res.returncode, 0, f"Config validation failed: {res.stdout}\n{res.stderr}")


if __name__ == "__main__":
    unittest.main()
