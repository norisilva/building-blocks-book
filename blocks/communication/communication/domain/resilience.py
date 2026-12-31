"""Explicit Resilience State Machine and Backoff Strategies for communication."""

from __future__ import annotations

import random
import threading
from enum import Enum
from typing import Any, Protocol

from communication import BLOCK_NAME, VERSION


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
    def __init__(self, backoff: BackoffStrategy, template_versions: dict[str, str], single_read_on_recovery: bool = True) -> None:
        self._backoff = backoff
        self._templates = dict(template_versions)
        self._single_read = single_read_on_recovery
        self._lock = threading.Lock()
        self._phase = WorkerPhase.STARTING
        self._ready = False
        self._streak = 0
        self._single_mode = False
        self._transport_ok = True
        self._counters = {
            "read": 0,
            "acked": 0,
            "published": 0,
            "no_rule": 0,
            "no_recipient": 0,
            "nacked": 0,
            "dead_lettered": 0,
            "no_subscriber": 0,
        }

    def mark_ready(self) -> None:
        with self._lock:
            self._ready = True
            self._phase = WorkerPhase.READY

    def set_transport_ok(self, ok: bool) -> None:
        with self._lock:
            self._transport_ok = ok

    def enter_pause(self, mark_single: bool = True) -> float:
        with self._lock:
            self._streak += 1
            self._phase = WorkerPhase.PAUSED
            if self._single_read and mark_single:
                self._single_mode = True
            return self._backoff.next_delay(self._streak)

    def exit_pause(self) -> None:
        with self._lock:
            if not self._ready:
                self._phase = WorkerPhase.STARTING
            elif self._single_mode:
                self._phase = WorkerPhase.RECOVERING_SINGLE
            else:
                self._phase = WorkerPhase.READY

    def clear_recovery(self) -> None:
        """Progress was made (ack, permanent rejection or clean empty poll): leave recovery."""
        with self._lock:
            self._single_mode = False
            self._streak = 0
            if self._ready:
                self._phase = WorkerPhase.READY

    def effective_batch_size(self, configured_max: int) -> int:
        with self._lock:
            return 1 if self._single_mode else configured_max

    def increment(self, counter: str, delta: int = 1) -> None:
        with self._lock:
            self._counters[counter] += delta

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "block": BLOCK_NAME,
                "version": VERSION,
                "status": self._status(),
                "ready": self._ready,
                "phase": self._phase.value,
                "dependencies": {"transport": "ok" if self._transport_ok else "unavailable"},
                "templates": dict(self._templates),
                "counters": dict(self._counters),
            }

    def _status(self) -> str:
        """unavailable: cannot work at all; degraded: working through a pause or single-read recovery."""
        if not self._ready or not self._transport_ok:
            return "unavailable"
        return "ok" if self._phase is WorkerPhase.READY else "degraded"
