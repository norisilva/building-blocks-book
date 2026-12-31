"""CLI entry point for python -m ingestion."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading

from ingestion.adapters.inbound.health_server import HealthHttpServer
from ingestion.adapters.outbound.observability import JsonStderrLogger
from ingestion.application.worker import IngestionWorker
from ingestion.bootstrap import build_app
from ingestion.config.loader import ConfigurationError, load_config, parse_port

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3
SIGNAL_POLL_SECONDS = 0.5
WORKER_JOIN_SECONDS = 10.0
SHUTDOWN_SIGNAL_NAMES = ("SIGTERM", "SIGINT", "SIGBREAK")


def install_shutdown_signals(shutdown_requested: threading.Event) -> None:
    for name in SHUTDOWN_SIGNAL_NAMES:
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: shutdown_requested.set())


def run_until_stopped(server: HealthHttpServer, worker: IngestionWorker, shutdown_requested: threading.Event) -> bool:
    """Serves until shutdown is requested; returns whether the worker stopped within the join timeout."""
    worker_thread = threading.Thread(target=worker.run_forever, daemon=True)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    worker_thread.start()
    server_thread.start()
    try:
        while not shutdown_requested.wait(SIGNAL_POLL_SECONDS):
            pass
    finally:
        worker.stop()
        server.shutdown()
        server.server_close()
        server_thread.join(WORKER_JOIN_SECONDS)
        worker_thread.join(WORKER_JOIN_SECONDS)
    return not worker_thread.is_alive()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the ingestion building block.")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    logger = JsonStderrLogger()

    cfg_path = args.config or os.environ.get("INGESTION_CONFIG")
    if not cfg_path:
        logger.log("error", "configuration file required via --config or INGESTION_CONFIG")
        return INVALID_CONFIG_EXIT

    try:
        port = parse_port(os.environ.get("INGESTION_PORT", "8110"))
    except ConfigurationError:
        logger.log("error", "INGESTION_PORT must be integer 0..65535")
        return INVALID_CONFIG_EXIT
    host = os.environ.get("INGESTION_HOST", "127.0.0.1")

    try:
        config = load_config(cfg_path, os.environ)
        server, worker, logger = build_app(config, host, port)
    except ConfigurationError as exc:
        logger.log("error", "invalid configuration", detail=str(exc))
        return INVALID_CONFIG_EXIT
    except OSError:
        logger.log("error", "unable to bind port", host=host, port=port)
        return PORT_BUSY_EXIT

    shutdown_requested = threading.Event()
    install_shutdown_signals(shutdown_requested)
    logger.log("info", "listening", host=host, port=server.server_address[1])
    stopped_cleanly = run_until_stopped(server, worker, shutdown_requested)
    logger.log("info", "stopped", worker_stopped=stopped_cleanly)
    return 0


if __name__ == "__main__":
    sys.exit(main())
