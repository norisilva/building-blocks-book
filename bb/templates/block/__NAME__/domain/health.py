"""Health report of the block, free of any I/O."""

from __future__ import annotations

from dataclasses import dataclass

BLOCK_NAME = "__NAME__"
BLOCK_VERSION = "0.1.0"


@dataclass(frozen=True)
class HealthReport:
    status: str
    ready: bool

    def as_dict(self) -> dict[str, object]:
        return {"block": BLOCK_NAME, "version": BLOCK_VERSION, "status": self.status, "ready": self.ready}
