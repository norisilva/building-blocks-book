"""Entry point for python -m __NAME__."""

from __future__ import annotations

import argparse
import json
import os
import sys

from __NAME__.bootstrap import build_server
from __NAME__.config.loader import ENV_PREFIX, ConfigurationError, load_config

INVALID_CONFIG_EXIT = 2
PORT_BUSY_EXIT = 3


def _log(level: str, message: str, **fields: object) -> None:
    sys.stderr.write(json.dumps({"level": level, "block": "__NAME__", "message": message, **fields}) + "\n")
    sys.stderr.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="__NAME__")
    parser.add_argument("--config", default=os.environ.get(f"{ENV_PREFIX}_CONFIG"))
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config, os.environ)
    except ConfigurationError as exc:
        _log("error", "invalid configuration", detail=str(exc))
        return INVALID_CONFIG_EXIT
    try:
        server = build_server(config)
    except OSError:
        _log("error", "unable to bind port", host=config["host"], port=config["port"])
        return PORT_BUSY_EXIT
    with server:
        _log("info", "listening", host=config["host"], port=server.server_address[1])
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
