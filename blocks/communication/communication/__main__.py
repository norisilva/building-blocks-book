"""CLI entry point for python -m communication."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading

from communication.adapters.inbound.health_server import HealthHttpServer
from communication.adapters.outbound.observability import JsonStderrLogger
from communication.application.worker import CommunicationWorker
from communication.bootstrap import build_app
from communication.config.loader import ConfigurationError, load_config_and_templates
from communication.domain.errors import TransportConfigurationError
from communication.ports.outbound import StructuredLogger

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3
WORKER_STOP_TIMEOUT_SECONDS = 30


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the communication building block.")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    logger = JsonStderrLogger()

    cfg_path = args.config or os.environ.get("COMMUNICATION_CONFIG")
    if not cfg_path:
        logger.log("error", "configuration file required via --config or COMMUNICATION_CONFIG")
        return INVALID_CONFIG_EXIT

    raw_port = os.environ.get("COMMUNICATION_PORT", "8140")
    if not raw_port.isdigit() or int(raw_port) > 65535:
        logger.log("error", "COMMUNICATION_PORT must be integer 0..65535")
        return INVALID_CONFIG_EXIT
    port = int(raw_port)
    host = os.environ.get("COMMUNICATION_HOST", "127.0.0.1")

    try:
        config, templates = load_config_and_templates(cfg_path, os.environ)
        server, worker, logger = build_app(config, templates, host, port)
    except (ConfigurationError, TransportConfigurationError) as exc:
        logger.log("error", "invalid configuration", detail=str(exc))
        return INVALID_CONFIG_EXIT
    except OSError:
        logger.log("error", "unable to bind port", host=host, port=port)
        return PORT_BUSY_EXIT

    install_stop_signals()
    return serve_until_stopped(server, worker, logger)


def install_stop_signals() -> None:
    """Stop cleanly on SIGTERM and, where the platform has it, on the console break signal."""
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)


def serve_until_stopped(server: HealthHttpServer, worker: CommunicationWorker, logger: StructuredLogger) -> int:
    """Serve health until interrupted or shut down, then stop the worker and wait for it."""
    thread = threading.Thread(target=worker.run_forever, name="communication-worker", daemon=True)
    thread.start()
    with server:
        logger.log("info", "listening", host=server.server_address[0], port=server.server_address[1])
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            worker.stop()
            thread.join(WORKER_STOP_TIMEOUT_SECONDS)
    logger.log("info", "stopped", worker_stopped=not thread.is_alive())
    return 0


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    sys.exit(main())
