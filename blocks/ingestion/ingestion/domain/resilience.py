"""Explicit Resilience State Machine and customizable Backoff Strategies."""

from __future__ import annotations

import random
import threading
from enum import Enum
from typing import Any, Protocol

from ingestion import BLOCK_NAME, VERSION


REQUIRED_DEPENDENCIES = ("transport", "destination")


class WorkerPhase(str, Enum):
    STARTING = "starting"
    READY = "ready"
    PAUSED = "paused"
    RECOVERING_SINGLE = "recovering_single"


class BackoffStrategy(Protocol):
    def next_delay(self, attempt: int) -> float: ...


class ExponentialBackoff:
    def __init__(self, initial_seconds: float, max_seconds: float) -> None:
        self._initial = initial_seconds
        self._max = max_seconds

    def next_delay(self, attempt: int) -> float:
        return min(self._initial * (2 ** max(0, attempt - 1)), self._max)


class ExponentialJitterBackoff:
    def __init__(self, initial_seconds: float, max_seconds: float) -> None:
        self._base = ExponentialBackoff(initial_seconds, max_seconds)

    def next_delay(self, attempt: int) -> float:
        cap = self._base.next_delay(attempt)
        return round(cap * random.uniform(0.5, 1.0), 3)


class LinearBackoff:
    def __init__(self, initial_seconds: float, max_seconds: float) -> None:
        self._initial = initial_seconds
        self._max = max_seconds

    def next_delay(self, attempt: int) -> float:
        return min(self._initial * max(1, attempt), self._max)


def build_backoff_strategy(name: str, initial_seconds: float, max_seconds: float) -> BackoffStrategy:
    if name == "linear":
        return LinearBackoff(initial_seconds, max_seconds)
    if name == "exponential_jitter":
        return ExponentialJitterBackoff(initial_seconds, max_seconds)
    return ExponentialBackoff(initial_seconds, max_seconds)


class ResilienceStateMachine:
    """Tracks lifecycle phase, dependency health, single-read recovery topics, and counters."""

    def __init__(self, backoff: BackoffStrategy, single_read_on_recovery: bool = True) -> None:
        self._backoff = backoff
        self._single_read_enabled = single_read_on_recovery
        self._lock = threading.Lock()
        self._phase = WorkerPhase.STARTING
        self._ready = False
        self._failure_streak = 0
        self._single_read_topics: set[str] = set()
        self._dependencies: dict[str, str] = {"transport": "ok", "destination": "ok"}
        self._counters = {
            "read": 0,
            "acked": 0,
            "delivered": 0,
            "published": 0,
            "duplicates": 0,
            "nacked": 0,
            "dead_lettered": 0,
            "no_subscriber": 0,
        }

    def register_dependency(self, name: str) -> None:
        with self._lock:
            self._dependencies.setdefault(name, "ok")

    def mark_ready(self) -> None:
        with self._lock:
            self._ready = True
            self._phase = WorkerPhase.READY
            self._failure_streak = 0

    def set_dependency(self, name: str, ok: bool) -> None:
        with self._lock:
            self._dependencies[name] = "ok" if ok else "unavailable"

    def enter_pause(self, topic: str | None = None) -> float:
        with self._lock:
            self._failure_streak += 1
            self._phase = WorkerPhase.PAUSED
            if self._single_read_enabled and topic:
                self._single_read_topics.add(topic)
            return self._backoff.next_delay(self._failure_streak)

    def exit_pause(self) -> None:
        with self._lock:
            if not self._ready:
                self._phase = WorkerPhase.STARTING
            elif self._single_read_topics:
                self._phase = WorkerPhase.RECOVERING_SINGLE
            else:
                self._phase = WorkerPhase.READY

    def on_topic_ack(self, topic: str) -> None:
        with self._lock:
            self._failure_streak = 0
            self._leave_single_read(topic)

    def on_topic_recovered(self, topic: str) -> None:
        """A clean empty poll or a permanent rejection leaves nothing to retry one by one."""
        with self._lock:
            self._leave_single_read(topic)

    def _leave_single_read(self, topic: str) -> None:
        self._single_read_topics.discard(topic)
        if self._ready and not self._single_read_topics and self._phase is WorkerPhase.RECOVERING_SINGLE:
            self._phase = WorkerPhase.READY

    def effective_batch_size(self, topic: str, configured_max: int) -> int:
        with self._lock:
            return 1 if topic in self._single_read_topics else configured_max

    def increment(self, counter: str, delta: int = 1) -> None:
        with self._lock:
            self._counters[counter] += delta

    def _status(self) -> str:
        required_down = any(self._dependencies[name] != "ok" for name in REQUIRED_DEPENDENCIES)
        if not self._ready or required_down:
            return "unavailable"
        all_ok = all(value == "ok" for value in self._dependencies.values())
        return "ok" if self._phase is WorkerPhase.READY and all_ok else "degraded"

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "block": BLOCK_NAME,
                "version": VERSION,
                "status": self._status(),
                "ready": self._ready,
                "phase": self._phase.value,
                "dependencies": dict(self._dependencies),
                "counters": dict(self._counters),
            }
