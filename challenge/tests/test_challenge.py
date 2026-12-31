"""Unit tests for the challenge reference decision rules and skeleton configs."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = CHALLENGE_ROOT.parent


def _load_reference_decision():
    spec = importlib.util.spec_from_file_location("ref_decision", CHALLENGE_ROOT / "reference-solution/decision.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["ref_decision"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestChallengeReferenceDecision(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = _load_reference_decision()

    def test_rule_order_and_boundaries(self) -> None:
        decide = self.mod.decide
        Decision = self.mod.Decision
        self.assertEqual(decide({"amount_cents": 0, "origin_channel": "channel-a"}), Decision(False, "zero amount"))
        self.assertEqual(decide({"amount_cents": 100_000, "origin_channel": "channel-a"}), Decision(True, "within limit"))
        self.assertEqual(decide({"amount_cents": 100_001, "origin_channel": "channel-c"}), Decision(False, "amount above limit"))
        self.assertEqual(decide({"amount_cents": 50_000, "origin_channel": "channel-c"}), Decision(True, "within limit"))
        self.assertEqual(decide({"amount_cents": 50_001, "origin_channel": "channel-c"}), Decision(False, "amount above channel limit"))

    def test_skeleton_configs_validate_with_bb_cli(self) -> None:
        res = subprocess.run(
            [sys.executable, "-m", "bb", "validate", str(CHALLENGE_ROOT / "skeleton/config")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
