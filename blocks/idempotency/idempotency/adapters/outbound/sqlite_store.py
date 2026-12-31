"""SQLite implementation of KeyRepository outbound port."""

from __future__ import annotations

import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

from idempotency.domain.errors import (
    AlreadyCompletedError,
    KeyNotFoundError,
    OwnerMismatchError,
    StorageUnavailableError,
)
from idempotency.domain.models import KeyRecord, KeyStatus, ReservationResult

LOCK_RETRY_SECONDS = 0.01


class SqliteKeyRepository:
    def __init__(
        self,
        db_path: Path,
        timeout_seconds: float = 1.0,
        clock=time.time,
        purge_interval_seconds: float = 60.0,
    ) -> None:
        self._clock = clock
        self._timeout = timeout_seconds
        self._purge_interval = purge_interval_seconds
        self._next_purge_at = clock() + purge_interval_seconds
        self._lock = threading.Lock()
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_path.touch()
        except OSError as exc:
            raise StorageUnavailableError("Unable to create SQLite database file") from exc
        self._uri = f"{db_path.resolve().as_uri()}?mode=rw"
        with self._transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS keys (
                    key TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    retention_seconds REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS keys_expires_at ON keys (expires_at)")
            conn.execute("DELETE FROM keys WHERE expires_at <= ?", (self._clock(),))

    def reserve(self, key: str, lease_seconds: float, retention_seconds: float) -> ReservationResult:
        with self._transaction() as conn:
            now = self._clock()
            self._purge_expired_if_due(conn, now)
            conn.execute("DELETE FROM keys WHERE key = ? AND expires_at <= ?", (key, now))
            created = (
                conn.execute(
                    "INSERT INTO keys VALUES (?, ?, ?, ?, ?) ON CONFLICT (key) DO NOTHING",
                    (key, KeyStatus.IN_PROGRESS.value, secrets.token_hex(16), now + lease_seconds, retention_seconds),
                ).rowcount
                == 1
            )
            record = self._read(conn, key)
            return ReservationResult(record=record, created=created, remaining_seconds=record.expires_at - now)

    def complete(self, key: str, owner: str) -> bool:
        with self._transaction() as conn:
            now = self._clock()
            conn.execute("DELETE FROM keys WHERE key = ? AND expires_at <= ?", (key, now))
            record = self._read(conn, key)
            if record.owner != owner:
                raise OwnerMismatchError("Owner does not match active lease.")
            if record.status is KeyStatus.COMPLETED:
                return False
            conn.execute(
                "UPDATE keys SET status = ?, expires_at = ? WHERE key = ?",
                (KeyStatus.COMPLETED.value, now + record.retention_seconds, key),
            )
            return True

    def release(self, key: str, owner: str) -> bool:
        with self._transaction() as conn:
            now = self._clock()
            conn.execute("DELETE FROM keys WHERE key = ? AND expires_at <= ?", (key, now))
            try:
                record = self._read(conn, key)
            except KeyNotFoundError:
                return False
            if record.status is KeyStatus.COMPLETED:
                raise AlreadyCompletedError("Completed keys cannot be released.")
            if record.owner != owner:
                raise OwnerMismatchError("Owner does not match active lease.")
            conn.execute("DELETE FROM keys WHERE key = ?", (key,))
            return True

    def get(self, key: str) -> KeyRecord:
        with self._transaction() as conn:
            record = self._read(conn, key)
            if record.expires_at <= self._clock():
                raise KeyNotFoundError("Key expired.")
            return record

    def check_health(self) -> None:
        with self._transaction() as conn:
            conn.execute("SELECT 1 FROM keys LIMIT 1").fetchone()

    def _purge_expired_if_due(self, conn: sqlite3.Connection, now: float) -> None:
        if now < self._next_purge_at:
            return
        conn.execute("DELETE FROM keys WHERE expires_at <= ?", (now,))
        self._next_purge_at = now + self._purge_interval

    @contextmanager
    def _transaction(self):
        """One write transaction; the in-process lock, the file lock and the statements share one deadline."""
        deadline = time.monotonic() + self._timeout
        if not self._lock.acquire(timeout=self._timeout):
            raise StorageUnavailableError("database is busy")
        try:
            # timeout=0: the SQLite busy handler restarts its wait at every locking step, so the wait is counted here.
            with closing(sqlite3.connect(self._uri, uri=True, isolation_level=None, timeout=0)) as conn:
                _retry_until(deadline, conn, "BEGIN IMMEDIATE")
                yield conn
                _retry_until(deadline, conn, "COMMIT")
        except sqlite3.Error as exc:
            raise StorageUnavailableError(str(exc)) from exc
        finally:
            self._lock.release()

    @staticmethod
    def _read(conn: sqlite3.Connection, key: str) -> KeyRecord:
        row = conn.execute(
            "SELECT key, status, owner, expires_at, retention_seconds FROM keys WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None:
            raise KeyNotFoundError("Key not found.")
        return KeyRecord(
            key=str(row[0]),
            status=KeyStatus(str(row[1])),
            owner=str(row[2]),
            expires_at=float(row[3]),
            retention_seconds=float(row[4]),
        )



def _retry_until(deadline: float, conn: sqlite3.Connection, statement: str) -> None:
    """Run a statement that needs a file lock, retrying while another process holds it and time remains."""
    while True:
        try:
            conn.execute(statement)
            return
        except sqlite3.OperationalError as exc:
            contended = "locked" in str(exc) or "busy" in str(exc)
            if not contended or time.monotonic() >= deadline:
                raise
            time.sleep(min(LOCK_RETRY_SECONDS, max(deadline - time.monotonic(), 0.0)))
