"""Entry point for python -m product."""

from __future__ import annotations

import os
import sys

from product.server import ProductHandler, ProductServer, log_json

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3


def main() -> int:
    raw_port = os.environ.get("PRODUCT_PORT", "8200")
    if not (raw_port.isascii() and raw_port.isdigit()) or int(raw_port) > 65535:
        log_json("error", "PRODUCT_PORT must be integer 0..65535")
        return INVALID_CONFIG_EXIT
    host = os.environ.get("PRODUCT_HOST", "127.0.0.1")
    try:
        server = ProductServer((host, int(raw_port)), ProductHandler)
    except OSError:
        log_json("error", "unable to bind port", host=host, port=int(raw_port))
        return PORT_BUSY_EXIT
    with server:
        log_json("info", "listening", host=host, port=server.server_address[1])
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
