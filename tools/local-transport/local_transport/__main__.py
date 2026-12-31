"""Entry point for python -m local_transport."""

from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path
from typing import Callable

from local_transport.server import TransportServer, log_json, parse_plain_integer
from local_transport.store import LocalTransportStore, StorageUnavailableError

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3


def install_shutdown_handlers(server: TransportServer, register: Callable | None = None) -> Callable:
    """Makes SIGTERM and, where it exists, SIGBREAK (Ctrl+Break on Windows) end the serving loop, as Ctrl+C does."""

    def request_shutdown(signum, frame) -> None:
        # shutdown() waits for the loop this handler interrupts, so it runs on another thread.
        threading.Thread(target=server.shutdown, daemon=True).start()

    register = register or signal.signal
    register(signal.SIGTERM, request_shutdown)
    if hasattr(signal, "SIGBREAK"):
        register(signal.SIGBREAK, request_shutdown)
    return request_shutdown


def serve_until_stopped(server: TransportServer, store: LocalTransportStore) -> None:
    """Serves until SIGTERM, Ctrl+Break or Ctrl+C, then closes the listening socket and the store."""
    install_shutdown_handlers(server)
    try:
        with server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        store.close()


def main() -> int:
    port = parse_plain_integer(os.environ.get("TRANSPORT_PORT", "8090"))
    if port is None or port > 65535:
        log_json("error", "TRANSPORT_PORT must be integer between 0 and 65535")
        return INVALID_CONFIG_EXIT
    host = os.environ.get("TRANSPORT_HOST", "127.0.0.1")
    data_dir = Path(os.environ.get("TRANSPORT_DATA", "local-data"))
    try:
        store = LocalTransportStore(data_dir / "transport.sqlite")
    except StorageUnavailableError as exc:
        log_json("error", "Unable to open transport storage", detail=str(exc))
        return INVALID_CONFIG_EXIT
    try:
        server = TransportServer((host, port), store)
    except OSError:
        log_json("error", "Unable to bind transport port", host=host, port=port)
        return PORT_BUSY_EXIT
    log_json("info", "listening", host=host, port=server.server_address[1])
    serve_until_stopped(server, store)
    return 0


if __name__ == "__main__":
    sys.exit(main())
