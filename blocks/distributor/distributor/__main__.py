"""CLI entry point for python -m distributor."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading

from distributor.adapters.inbound.health_server import HealthHttpServer
from distributor.adapters.outbound.observability import JsonStderrLogger
from distributor.application.worker import DistributorWorker
from distributor.bootstrap import build_app
from distributor.config.loader import ConfigurationError, load_config
from distributor.domain.errors import TransportConfigurationError
from distributor.ports.outbound import StructuredLogger

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3
STOP_POLL_SECONDS = 0.2
JOIN_TIMEOUT_SECONDS = 30


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the distributor building block.")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    logger = JsonStderrLogger()

    cfg_path = args.config or os.environ.get("DISTRIBUTOR_CONFIG")
    if not cfg_path:
        logger.log("error", "configuration file required via --config or DISTRIBUTOR_CONFIG")
        return INVALID_CONFIG_EXIT

    raw_port = os.environ.get("DISTRIBUTOR_PORT", "8130")
    if not raw_port.isdigit() or int(raw_port) > 65535:
        logger.log("error", "DISTRIBUTOR_PORT must be integer 0..65535")
        return INVALID_CONFIG_EXIT
    port = int(raw_port)
    host = os.environ.get("DISTRIBUTOR_HOST", "127.0.0.1")

    try:
        config = load_config(cfg_path, os.environ)
        server, worker, logger = build_app(config, host, port)
    except (ConfigurationError, TransportConfigurationError) as exc:
        logger.log("error", "invalid configuration", detail=str(exc))
        return INVALID_CONFIG_EXIT
    except OSError:
        logger.log("error", "unable to bind port", host=host, port=port)
        return PORT_BUSY_EXIT

    stop = threading.Event()
    install_stop_signals(stop)
    serve_until_stopped(server, worker, logger, stop)
    return 0


def install_stop_signals(stop: threading.Event) -> None:
    """SIGTERM (and Ctrl+Break on Windows) ask for the same clean stop as Ctrl+C."""
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda signum, frame: stop.set())


def serve_until_stopped(
    server: HealthHttpServer, worker: DistributorWorker, logger: StructuredLogger, stop: threading.Event
) -> None:
    """Runs the worker and the health server until a stop is requested, then joins both."""
    threads = [
        threading.Thread(target=worker.run_forever, name="distributor-worker"),
        threading.Thread(target=server.serve_forever, name="distributor-health"),
    ]
    for thread in threads:
        thread.start()
    logger.log("info", "listening", host=server.server_address[0], port=server.server_address[1])
    try:
        while not stop.wait(STOP_POLL_SECONDS):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop()
        server.shutdown()
        for thread in threads:
            thread.join(JOIN_TIMEOUT_SECONDS)
        server.server_close()
        logger.log("info", "stopped")


if __name__ == "__main__":
    sys.exit(main())
