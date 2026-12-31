"""Structured JSON stderr logger for catalog."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any

from catalog import BLOCK_NAME


class JsonStderrLogger:
    def log(self, level: str, message: str, **fields: Any) -> None:
        record = {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": level,
            "block": BLOCK_NAME,
            "message": message,
            **fields,
        }
        sys.stderr.write(json.dumps(record) + "\n")
        sys.stderr.flush()
