"""Starts the full building blocks environment interactively."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

from runtime.environment import REPO_ROOT, LocalEnvironment
from runtime.environment import EnvironmentError as StackError

USER_ERROR_EXIT_CODE = 2


def _stop_on_termination_request() -> None:
    """Turns SIGTERM (and Ctrl+Break on Windows) into the same orderly stop as Ctrl+C."""
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.default_int_handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start the full local building blocks stack.")
    parser.add_argument("--dir", dest="product_dir", default=str(REPO_ROOT / "challenge/skeleton"))
    parser.add_argument("--decision", default=None)
    parser.add_argument("--free-ports", action="store_true")
    parser.add_argument("--transport-url", default=None)
    args = parser.parse_args(argv)

    decision = Path(args.decision) if args.decision else None
    _stop_on_termination_request()
    try:
        return _run_until_interrupted(args, decision)
    except KeyboardInterrupt:
        return 0


def _run_until_interrupted(args: argparse.Namespace, decision: Path | None) -> int:
    with LocalEnvironment(
        Path(args.product_dir),
        decision_file=decision,
        free_ports=args.free_ports,
        transport_url=args.transport_url,
    ) as env:
        for name, url in env.urls.items():
            print(f"{name:<18} {url}")
        print(f"{'workdir':<18} {env.workdir}")
        print("All ready. Press Ctrl+C to stop.", flush=True)
        while True:
            time.sleep(0.5)


def run_from_command_line(argv: list[str] | None = None) -> int:
    """Entry point of `python -m runtime.up`: a user error is one line on stderr, not a traceback."""
    try:
        return main(argv)
    except StackError as exc:
        print(f"runtime.up: error: {exc}", file=sys.stderr)
        return USER_ERROR_EXIT_CODE


if __name__ == "__main__":
    sys.exit(run_from_command_line())
