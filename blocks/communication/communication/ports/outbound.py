"""Outbound ports for communication."""

from __future__ import annotations

from typing import Any, Protocol


class EventTransportPort(Protocol):
    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None: ...

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict[str, Any]]: ...

    def ack(self, topic: str, receipt: str) -> bool: ...

    def nack(
        self,
        topic: str,
        receipts: list[str],
        reason: str,
        delay_seconds: float = 0.0,
        permanent: bool = False,
    ) -> int: ...

    def publish(self, topic: str, event: dict[str, Any]) -> int | None: ...


class StructuredLogger(Protocol):
    def log(self, level: str, message: str, event: dict[str, Any] | None = None, **fields: Any) -> None: ...
