"""Tests of what the CLI prints and leaves behind: real UTF-8, hints that match the guide, a clean temp dir."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bb import __main__ as cli

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github/workflows/ci.yml"
TEMP_VARS = ("TMP", "TEMP", "TMPDIR")
FAKE_TERRAFORM = "import sys, tempfile\nfrom pathlib import Path\n(Path(tempfile.gettempdir()) / 'provider-residue.bin').write_bytes(b'x')\n"


def _bb(args: list[str], **env: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([sys.executable, "-m", "bb", *args], cwd=REPO_ROOT, env=dict(os.environ, **env), capture_output=True)


def _fake_terraform(directory: Path) -> Path:
    script = directory / "fake_terraform.py"
    script.write_text(FAKE_TERRAFORM, encoding="utf-8")
    if os.name == "nt":
        command = directory / "terraform.cmd"
        command.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        command = directory / "terraform"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        command.chmod(0o755)
    return command


def _help_of(command: str) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.suppress(SystemExit):
        cli.main([command, "--help"])
    return " ".join(buffer.getvalue().split())


class TestTfCheckLeavesNoResidue(unittest.TestCase):
    def test_what_terraform_writes_in_its_temp_dir_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tools, tempfile.TemporaryDirectory() as user_temp:
            env = {name: user_temp for name in TEMP_VARS}
            res = _bb(["tf-check"], TF_CMD=str(_fake_terraform(Path(tools))), **env)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(sorted(path.name for path in Path(user_temp).iterdir()), [])


class TestDiscoverOutput(unittest.TestCase):
    def test_portuguese_is_printed_as_utf8_and_not_as_escapes(self) -> None:
        res = _bb(["discover", "--query", "duplicidade", "--locale", "pt-BR"], PYTHONIOENCODING="cp1252")
        self.assertEqual(res.returncode, 0, res.stderr)
        text = res.stdout.decode("utf-8")
        self.assertIn("Idempotência", text)
        self.assertNotIn("\\u00", text)


class TestInitProductHint(unittest.TestCase):
    def test_next_hint_uses_free_ports_like_the_guide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = _bb(["init-product", "store", "--dir", str(Path(tmp) / "prod")])
            self.assertEqual(res.returncode, 0, res.stderr)
            hint = [line for line in res.stdout.decode("utf-8").splitlines() if line.startswith("Next:")]
            self.assertEqual(len(hint), 1)
            self.assertTrue(hint[0].rstrip().endswith("--free-ports"), hint[0])

    def test_up_options_have_help_text(self) -> None:
        text = _help_of("up")
        self.assertIn("--free-ports Pick free local ports", text)
        self.assertIn("--decision DECISION Path of the decision", text)
        self.assertIn("--transport-url TRANSPORT_URL Use an already running transport", text)


class TestVerifyExpectBlocks(unittest.TestCase):
    def test_expected_count_is_passed_to_a_verifier_that_supports_it(self) -> None:
        args = cli.build_verify_args("blocks", as_json=False, expect_blocks=5, verifier_help="--expect-blocks N")
        self.assertEqual(args, ["--blocks-dir", "blocks", "--expect-blocks", "5"])

    def test_nothing_is_added_when_no_count_is_asked(self) -> None:
        args = cli.build_verify_args("blocks", as_json=True, expect_blocks=None, verifier_help="")
        self.assertEqual(args, ["--blocks-dir", "blocks", "--json"])

    def test_a_verifier_without_the_flag_is_an_error_and_not_a_silent_pass(self) -> None:
        with self.assertRaises(cli.UsageError):
            cli.build_verify_args("blocks", as_json=False, expect_blocks=5, verifier_help="--json")

    def test_verify_help_lists_the_flag(self) -> None:
        self.assertIn("--expect-blocks N Fail unless exactly N blocks", _help_of("verify"))

    def test_ci_states_how_many_blocks_it_expects(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        count = sum(1 for path in (REPO_ROOT / "blocks").iterdir() if (path / "block.json").is_file())
        self.assertIn(f"run: python -m bb verify --expect-blocks {count}\n", text)


if __name__ == "__main__":
    unittest.main()
