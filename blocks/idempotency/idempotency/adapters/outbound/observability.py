"""Structured JSON stderr logger adapter."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any

from idempotency import BLOCK_NAME


def utc_iso(timestamp: float | None = None) -> str:
    if timestamp is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class JsonStderrLogger:
    def log(self, level: str, message: str, **fields: Any) -> None:
        payload = {
            "timestamp": utc_iso(),
            "level": level,
            "block": BLOCK_NAME,
            "message": message,
            **fields,
        }
        sys.stderr.write(json.dumps(payload) + "\n")
        sys.stderr.flush()
