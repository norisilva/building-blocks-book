"""Pure domain entities and value objects for idempotency."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class KeyStatus(str, Enum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@dataclass(frozen=True)
class KeyRecord:
    key: str
    status: KeyStatus
    owner: str
    expires_at: float
    retention_seconds: float


@dataclass(frozen=True)
class ReservationResult:
    record: KeyRecord
    created: bool
    remaining_seconds: float
