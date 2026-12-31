"""Structured JSON stderr logger for communication."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any

from communication import BLOCK_NAME


class JsonStderrLogger:
    def log(self, level: str, message: str, event: dict[str, Any] | None = None, **fields: Any) -> None:
        record: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": level,
            "block": BLOCK_NAME,
            "message": message,
        }
        if isinstance(event, dict):
            if isinstance(event.get("id"), str):
                record["event_id"] = event["id"]
            if isinstance(event.get("correlationid"), str):
                record["correlation_id"] = event["correlationid"]
        record.update(fields)
        sys.stderr.write(json.dumps(record) + "\n")
        sys.stderr.flush()
