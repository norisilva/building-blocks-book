"""CLI entry point for python -m verifier."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from verifier.rules import RULES, Violation, list_blocks, rule_id, verify_all

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_NO_BLOCKS = 2
DEFAULT_TIMEOUT_SECONDS = 120.0
PACKAGE_PARENT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    """Verify in a child process under a time limit, so that no block file can hang the caller."""
    args = _parse(argv)
    if args.worker:
        return _verify(args)
    try:
        done = subprocess.run(
            _worker_command(args),
            env=_worker_environment(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=args.timeout,
        )
    except subprocess.TimeoutExpired:
        # subprocess.run has already killed the child and waited for it.
        return _report_timeout(args)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode if done.returncode >= 0 else EXIT_VIOLATIONS


def _parse(argv: list[str] | None) -> argparse.Namespace:
    default_blocks = Path(__file__).resolve().parents[3] / "blocks"
    parser = argparse.ArgumentParser(description="Verify all 16 Architectural Fitness Functions across building blocks.")
    parser.add_argument("--blocks-dir", default=str(default_blocks))
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--expect-blocks", type=int, default=None, help="fail with exit code 2 unless exactly N blocks are found")
    parser.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=DEFAULT_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help="stop the verification and exit with code 1 after this many seconds (default: %(default)g)",
    )
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _positive_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = 0.0
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError(f"expected a positive number of seconds, got {text!r}")
    return seconds


def _worker_command(args: argparse.Namespace) -> list[str]:
    command = [sys.executable, "-m", "verifier", "--worker", f"--blocks-dir={args.blocks_dir}"]
    if args.as_json:
        command.append("--json")
    if args.expect_blocks is not None:
        command.append(f"--expect-blocks={args.expect_blocks}")
    return command


def _worker_environment() -> dict[str, str]:
    """The child finds this package wherever the caller runs from and writes UTF-8 to its pipes."""
    inherited = os.environ.get("PYTHONPATH")
    search_path = os.pathsep.join(part for part in (str(PACKAGE_PARENT), inherited) if part)
    return dict(os.environ, PYTHONPATH=search_path, PYTHONIOENCODING="utf-8")


def _report_timeout(args: argparse.Namespace) -> int:
    message = (
        f"verification timed out after {args.timeout:g} s: "
        "a schema pattern, example or source file is too expensive to verify"
    )
    print(json.dumps({"ok": False, "error": message}, indent=2) if args.as_json else message)
    return EXIT_VIOLATIONS


def _verify(args: argparse.Namespace) -> int:
    blocks_dir = Path(args.blocks_dir)
    blocks = [block.name for block in list_blocks(blocks_dir)]
    violations = verify_all(blocks_dir)
    error = None if blocks else f"no blocks found in {blocks_dir}"
    if blocks and args.expect_blocks is not None and args.expect_blocks != len(blocks):
        error = f"expected {args.expect_blocks} blocks, found {len(blocks)} in {blocks_dir}"
    if args.as_json:
        print(json.dumps(_json_report(blocks, violations, error), indent=2))
    else:
        print("\n".join(_text_report(blocks, violations, error)))
    if error:
        return EXIT_NO_BLOCKS
    return EXIT_VIOLATIONS if violations else EXIT_OK


def _text_report(blocks: list[str], violations: list[Violation], error: str | None) -> list[str]:
    lines = [" ".join(part for part in (v.block, v.rule, _location(v), v.detail) if part) for v in violations]
    lines.append(f"{len(blocks)} blocks x {len(RULES)} rules, {len(violations)} violations")
    return [*lines, error] if error else lines


def _location(violation: Violation) -> str:
    """file:line of a violation; empty when unknown or when the detail already starts with the file."""
    if violation.file is None or violation.detail.startswith(violation.file):
        return ""
    if violation.line is None:
        return violation.file
    return f"{violation.file}:{violation.line}"


def _json_report(blocks: list[str], violations: list[Violation], error: str | None) -> dict[str, object]:
    report: dict[str, object] = {
        "ok": not violations and not error,
        "blocks": blocks,
        "rules": [rule_id(rule) for rule in RULES],
        "block_count": len(blocks),
        "rule_count": len(RULES),
        "violation_count": len(violations),
        "violations": [
            {"block": v.block, "rule": v.rule, "detail": v.detail, "file": v.file, "line": v.line} for v in violations
        ],
    }
    if error:
        report["error"] = error
    return report


if __name__ == "__main__":
    sys.exit(main())
