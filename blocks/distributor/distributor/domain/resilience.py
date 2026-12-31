"""Explicit Resilience State Machine and Backoff Strategies for distributor."""

from __future__ import annotations

import random
import threading
from enum import Enum
from typing import Any, Protocol

from distributor import BLOCK_NAME, VERSION


class WorkerPhase(str, Enum):
    STARTING = "starting"
    READY = "ready"
    PAUSED = "paused"
    RECOVERING_SINGLE = "recovering_single"


class BackoffStrategy(Protocol):
    def next_delay(self, attempt: int) -> float: ...


class ExponentialBackoff:
    def __init__(self, initial: float, maximum: float) -> None:
        self._initial, self._max = initial, maximum

    def next_delay(self, attempt: int) -> float:
        return min(self._initial * (2 ** max(0, attempt - 1)), self._max)


class ExponentialJitterBackoff:
    def __init__(self, initial: float, maximum: float) -> None:
        self._base = ExponentialBackoff(initial, maximum)

    def next_delay(self, attempt: int) -> float:
        return round(self._base.next_delay(attempt) * random.uniform(0.5, 1.0), 3)


class LinearBackoff:
    def __init__(self, initial: float, maximum: float) -> None:
        self._initial, self._max = initial, maximum

    def next_delay(self, attempt: int) -> float:
        return min(self._initial * max(1, attempt), self._max)


def build_backoff(name: str, initial: float, maximum: float) -> BackoffStrategy:
    if name == "linear":
        return LinearBackoff(initial, maximum)
    if name == "exponential_jitter":
        return ExponentialJitterBackoff(initial, maximum)
    return ExponentialBackoff(initial, maximum)


class ResilienceStateMachine:
    """Tracks readiness, per-topic failure streaks and counters behind one lock."""

    def __init__(self, backoff: BackoffStrategy, single_read_on_recovery: bool = True) -> None:
        self._backoff = backoff
        self._single_read = single_read_on_recovery
        self._lock = threading.Lock()
        self._ready = False
        self._streaks: dict[str | None, int] = {}
        self._paused: set[str | None] = set()
        self._single_topics: set[str] = set()
        self._failing_transport: set[str | None] = set()
        self._counters = {
            "read": 0,
            "acked": 0,
            "published": 0,
            "no_target": 0,
            "nacked": 0,
            "dead_lettered": 0,
            "no_subscriber": 0,
        }

    def mark_ready(self) -> None:
        with self._lock:
            self._ready = True

    def set_transport_ok(self, ok: bool, topic: str | None = None) -> None:
        with self._lock:
            if ok:
                self._failing_transport.discard(topic)
            else:
                self._failing_transport.add(topic)

    def enter_pause(self, topic: str | None = None) -> float:
        """Registers one failure of the topic and returns how long it must stay untouched."""
        with self._lock:
            self._streaks[topic] = self._streaks.get(topic, 0) + 1
            self._paused.add(topic)
            if self._single_read and topic:
                self._single_topics.add(topic)
            return self._backoff.next_delay(self._streaks[topic])

    def exit_pause(self, topic: str | None = None) -> None:
        with self._lock:
            self._paused.discard(topic)

    def on_topic_healthy(self, topic: str) -> None:
        """Clears the recovery state after an ack, a definitive rejection or a clean empty poll."""
        with self._lock:
            self._single_topics.discard(topic)
            self._streaks.pop(topic, None)

    def effective_batch_size(self, topic: str, configured_max: int) -> int:
        with self._lock:
            return 1 if topic in self._single_topics else configured_max

    def increment(self, counter: str, delta: int = 1) -> None:
        with self._lock:
            self._counters[counter] += delta

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            phase = self._phase()
            transport_ok = not self._failing_transport
            status = self._status(phase, transport_ok)
            return {
                "block": BLOCK_NAME,
                "version": VERSION,
                "status": status,
                "ready": self._ready,
                "phase": phase.value,
                "dependencies": {"transport": "ok" if transport_ok else "unavailable"},
                "counters": dict(self._counters),
            }

    def _status(self, phase: WorkerPhase, transport_ok: bool) -> str:
        """unavailable: never ready or transport down; degraded: working below normal; ok otherwise."""
        if not self._ready or not transport_ok:
            return "unavailable"
        return "ok" if phase is WorkerPhase.READY else "degraded"

    def _phase(self) -> WorkerPhase:
        if self._paused:
            return WorkerPhase.PAUSED
        if not self._ready:
            return WorkerPhase.STARTING
        if self._single_topics:
            return WorkerPhase.RECOVERING_SINGLE
        return WorkerPhase.READY
