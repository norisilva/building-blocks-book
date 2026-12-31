"""Tests for the 16 Architectural Fitness Functions verifier."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from verifier.rules import verify_all

REPO_BLOCKS = Path(__file__).resolve().parents[3] / "blocks"


class TestVerifierFitnessFunctions(unittest.TestCase):
    def test_repo_blocks_pass_all_sixteen_rules(self) -> None:
        violations = verify_all(REPO_BLOCKS)
        self.assertEqual(violations, [], f"Unexpected violations: {violations}")

    def test_r11_catches_hexagonal_boundary_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_dir = Path(tmp) / "blocks"
            shutil.copytree(REPO_BLOCKS, copy_dir, ignore=shutil.ignore_patterns(".terraform", "__pycache__"))
            bad_file = copy_dir / "idempotency/idempotency/domain/bad_dep.py"
            bad_file.write_text("from idempotency.adapters.outbound import memory_store\n", encoding="utf-8")
            violations = verify_all(copy_dir)
            self.assertTrue(any(v.block == "idempotency" and v.rule == "R11" for v in violations))

    def test_r06_catches_cross_block_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_dir = Path(tmp) / "blocks"
            shutil.copytree(REPO_BLOCKS, copy_dir, ignore=shutil.ignore_patterns(".terraform", "__pycache__"))
            bad_file = copy_dir / "catalog/catalog/domain/cross.py"
            bad_file.write_text("import idempotency\n", encoding="utf-8")
            violations = verify_all(copy_dir)
            self.assertTrue(any(v.block == "catalog" and v.rule == "R06" for v in violations))


if __name__ == "__main__":
    unittest.main()
