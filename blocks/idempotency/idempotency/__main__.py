"""CLI entry point for python -m idempotency."""

from __future__ import annotations

import argparse
import os
import signal
import sys

from idempotency.adapters.outbound.observability import JsonStderrLogger
from idempotency.bootstrap import build_server
from idempotency.config.loader import ConfigurationError, load_config
from idempotency.domain.errors import StorageUnavailableError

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
    parser = argparse.ArgumentParser(description="Run the idempotency building block.")
    parser.add_argument("--config", default=None, help="Optional JSON configuration file path.")
    args = parser.parse_args(argv)
    logger = JsonStderrLogger()
    try:
        config = load_config(args.config, os.environ)
        server, logger = build_server(config)
    except (ConfigurationError, StorageUnavailableError) as exc:
        logger.log("error", "configuration or storage startup error", detail=str(exc))
        return INVALID_CONFIG_EXIT
    except OSError:
        logger.log("error", "unable to bind port", host=config.http.host, port=config.http.port)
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
