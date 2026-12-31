"""CLI entry point for python -m catalog [mcp]."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from pathlib import Path

from catalog.adapters.outbound.observability import JsonStderrLogger
from catalog.bootstrap import build_http_server, build_mcp_server
from catalog.config.loader import ConfigurationError, load_config

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3
SHUTDOWN_SIGNAL_NAMES = ("SIGTERM", "SIGBREAK")


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def install_shutdown_signals() -> dict[int, object]:
    """Make SIGTERM (and Ctrl+Break on Windows) stop the server like Ctrl+C.

    Returns the handlers that were replaced, keyed by signal number.
    """
    previous: dict[int, object] = {}
    for name in SHUTDOWN_SIGNAL_NAMES:
        signum = getattr(signal, name, None)
        if signum is not None:
            previous[signum] = signal.signal(signum, _interrupt)
    return previous


def restore_signals(previous: dict[int, object]) -> None:
    for signum, handler in previous.items():
        signal.signal(signum, handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the catalog building block over HTTP or MCP stdio.")
    parser.add_argument("mode", nargs="?", choices=["http", "mcp"], default="http")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    logger = JsonStderrLogger()
    try:
        config = load_config(args.config, os.environ)
    except ConfigurationError as exc:
        logger.log("error", "invalid catalog configuration", detail=str(exc))
        return INVALID_CONFIG_EXIT
    missing_roots = [root for root in config.roots if not Path(root).is_dir()]
    if missing_roots:
        logger.log("error", "catalog root is not a directory", roots=missing_roots)
        return INVALID_CONFIG_EXIT

    if args.mode == "mcp":
        mcp = build_mcp_server(config)
        mcp.serve(sys.stdin.buffer, sys.stdout.buffer)
        return 0

    try:
        server, logger = build_http_server(config)
    except OSError:
        logger.log("error", "unable to bind catalog port", host=config.http.host, port=config.http.port)
        return PORT_BUSY_EXIT
    with server:
        logger.log("info", "listening", host=config.http.host, port=server.server_address[1])
        previous: dict[int, object] = {}
        try:
            previous = install_shutdown_signals()
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            restore_signals(previous)
    return 0


if __name__ == "__main__":
    sys.exit(main())
