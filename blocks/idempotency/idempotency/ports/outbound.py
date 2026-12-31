"""Outbound port definitions for idempotency."""

from __future__ import annotations

from typing import Any, Protocol

from idempotency.domain.models import KeyRecord, ReservationResult


class KeyRepository(Protocol):
    def reserve(self, key: str, lease_seconds: float, retention_seconds: float) -> ReservationResult: ...

    def complete(self, key: str, owner: str) -> bool: ...

    def release(self, key: str, owner: str) -> bool: ...

    def get(self, key: str) -> KeyRecord: ...

    def check_health(self) -> None: ...


class StructuredLogger(Protocol):
    def log(self, level: str, message: str, **fields: Any) -> None: ...
