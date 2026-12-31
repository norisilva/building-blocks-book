"""In-memory implementation of KeyRepository for lightweight tests and ephemeral dev runs."""

from __future__ import annotations

import secrets
import threading
import time

from idempotency.domain.errors import (
    AlreadyCompletedError,
    KeyNotFoundError,
    OwnerMismatchError,
)
from idempotency.domain.models import KeyRecord, KeyStatus, ReservationResult


class InMemoryKeyRepository:
    def __init__(self, clock=time.time, purge_interval_seconds: float = 60.0) -> None:
        self._clock = clock
        self._purge_interval = purge_interval_seconds
        self._next_purge_at = clock() + purge_interval_seconds
        self._lock = threading.Lock()
        self._records: dict[str, KeyRecord] = {}

    def reserve(self, key: str, lease_seconds: float, retention_seconds: float) -> ReservationResult:
        with self._lock:
            now = self._clock()
            self._purge_expired_if_due(now)
            existing = self._records.get(key)
            if existing and existing.expires_at > now:
                return ReservationResult(record=existing, created=False, remaining_seconds=existing.expires_at - now)
            record = KeyRecord(
                key=key,
                status=KeyStatus.IN_PROGRESS,
                owner=secrets.token_hex(16),
                expires_at=now + lease_seconds,
                retention_seconds=retention_seconds,
            )
            self._records[key] = record
            return ReservationResult(record=record, created=True, remaining_seconds=lease_seconds)

    def complete(self, key: str, owner: str) -> bool:
        with self._lock:
            now = self._clock()
            record = self._active_record(key, now)
            if record.owner != owner:
                raise OwnerMismatchError("Owner does not match active lease.")
            if record.status is KeyStatus.COMPLETED:
                return False
            self._records[key] = KeyRecord(
                key=record.key,
                status=KeyStatus.COMPLETED,
                owner=record.owner,
                expires_at=now + record.retention_seconds,
                retention_seconds=record.retention_seconds,
            )
            return True

    def release(self, key: str, owner: str) -> bool:
        with self._lock:
            now = self._clock()
            try:
                record = self._active_record(key, now)
            except KeyNotFoundError:
                return False
            if record.status is KeyStatus.COMPLETED:
                raise AlreadyCompletedError("Completed keys cannot be released.")
            if record.owner != owner:
                raise OwnerMismatchError("Owner does not match active lease.")
            del self._records[key]
            return True

    def get(self, key: str) -> KeyRecord:
        with self._lock:
            return self._active_record(key, self._clock())

    def check_health(self) -> None:
        return None

    def _purge_expired_if_due(self, now: float) -> None:
        if now < self._next_purge_at:
            return
        self._records = {key: record for key, record in self._records.items() if record.expires_at > now}
        self._next_purge_at = now + self._purge_interval

    def _active_record(self, key: str, now: float) -> KeyRecord:
        record = self._records.get(key)
        if record is None or record.expires_at <= now:
            self._records.pop(key, None)
            raise KeyNotFoundError("Key not found.")
        return record
