"""Outbound ports for ingestion block."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol


class LeaseState(str, Enum):
    CREATED = "created"
    COMPLETED = "completed"
    IN_PROGRESS = "in_progress"


@dataclass(frozen=True)
class LeaseTicket:
    state: LeaseState
    owner: str | None = None
    retry_after_seconds: int = 0


class EventTransportPort(Protocol):
    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None: ...

    def read(self, topic: str, max_messages: int) -> list[dict[str, Any]]: ...

    def ack(self, topic: str, receipt: str) -> bool: ...

    def nack(
        self,
        topic: str,
        receipts: list[str],
        reason: str,
        delay_seconds: float = 0.0,
        permanent: bool = False,
    ) -> None: ...

    def extend(self, topic: str, receipts: list[str], seconds: float) -> list[str]:
        """Makes each lease expire ``seconds`` from now without counting a delivery; returns the receipts extended."""
        ...

    def publish(self, topic: str, event: dict[str, Any]) -> int | None: ...


class DestinationPort(Protocol):
    def deliver(self, event: dict[str, Any]) -> dict[str, Any] | None: ...

    def check_health(self) -> bool: ...


class IdempotencyPort(Protocol):
    def reserve(self, key: str) -> LeaseTicket: ...

    def complete(self, key: str, owner: str) -> None: ...

    def release(self, key: str, owner: str) -> None: ...

    def check_health(self) -> bool: ...


class StructuredLogger(Protocol):
    def log(self, level: str, message: str, event: dict[str, Any] | None = None, **fields: Any) -> None: ...
