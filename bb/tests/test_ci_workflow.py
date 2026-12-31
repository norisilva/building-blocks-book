"""Tests that CI runs the same commands a person runs locally, with no hand-kept list of folders."""

from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github/workflows/ci.yml"


def _run_commands() -> list[str]:
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    return [line.split("run:", 1)[1].strip() for line in lines if line.strip().startswith("run:")]


class TestCiWorkflow(unittest.TestCase):
    def test_terraform_job_runs_bb_tf_check(self) -> None:
        self.assertIn("python -m bb tf-check", _run_commands())

    def test_suites_come_from_the_discovering_runner(self) -> None:
        self.assertIn("python run_tests.py", _run_commands())

    def test_no_block_folder_is_listed_by_hand(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        for block in sorted(path.name for path in (REPO_ROOT / "blocks").iterdir() if path.is_dir()):
            self.assertNotIn(f"blocks/{block}", text)

    def test_terraform_is_not_called_outside_bb(self) -> None:
        self.assertEqual([command for command in _run_commands() if command.startswith("terraform ")], [])


if __name__ == "__main__":
    unittest.main()
