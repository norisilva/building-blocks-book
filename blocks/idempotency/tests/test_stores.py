"""Store adapter tests: foreign locks, bounded waits and purge of expired rows."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

from idempotency.adapters.outbound.memory_store import InMemoryKeyRepository
from idempotency.adapters.outbound.sqlite_store import SqliteKeyRepository
from idempotency.domain.errors import StorageUnavailableError

BUSY_TIMEOUT = 0.3
CALLERS = 8


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestSqliteFileLockedByAnotherConnection(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "keys.sqlite"
        self.repository = SqliteKeyRepository(self.db_path, timeout_seconds=BUSY_TIMEOUT)

    def _reserve_concurrently(self) -> tuple[list[str], float]:
        outcomes: list[str] = []

        def reserve(index: int) -> None:
            try:
                self.repository.reserve(f"key-{index}", 60.0, 60.0)
                outcomes.append("reserved")
            except StorageUnavailableError:
                outcomes.append("unavailable")

        threads = [threading.Thread(target=reserve, args=(index,)) for index in range(CALLERS)]
        started = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return outcomes, time.monotonic() - started

    def test_waits_of_concurrent_callers_do_not_add_up(self) -> None:
        with closing(sqlite3.connect(self.db_path, isolation_level=None)) as foreign:
            foreign.execute("BEGIN EXCLUSIVE")
            outcomes, elapsed = self._reserve_concurrently()
            foreign.execute("ROLLBACK")
        self.assertEqual(outcomes, ["unavailable"] * CALLERS)
        self.assertLess(elapsed, BUSY_TIMEOUT * 3, "each caller must fail within one shared time budget")

    def test_health_check_fails_within_the_budget_and_recovers(self) -> None:
        with closing(sqlite3.connect(self.db_path, isolation_level=None)) as foreign:
            foreign.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            with self.assertRaises(StorageUnavailableError):
                self.repository.check_health()
            self.assertLess(time.monotonic() - started, BUSY_TIMEOUT * 3)
            foreign.execute("ROLLBACK")
        self.repository.check_health()
        outcomes, _ = self._reserve_concurrently()
        self.assertEqual(outcomes, ["reserved"] * CALLERS)


class TestExpiredRowsArePurged(unittest.TestCase):
    def _fill_and_expire(self, repository, clock: FakeClock) -> None:
        for index in range(50):
            repository.reserve(f"expired-{index}", 1.0, 1.0)
        clock.advance(120.0)
        repository.reserve("fresh", 60.0, 60.0)

    def test_sqlite_purges_expired_rows_of_other_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "keys.sqlite"
            clock = FakeClock()
            repository = SqliteKeyRepository(db_path, clock=clock, purge_interval_seconds=60.0)
            self._fill_and_expire(repository, clock)
            with closing(sqlite3.connect(db_path)) as conn:
                keys = [row[0] for row in conn.execute("SELECT key FROM keys")]
        self.assertEqual(keys, ["fresh"])

    def test_sqlite_does_not_purge_before_the_interval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "keys.sqlite"
            clock = FakeClock()
            repository = SqliteKeyRepository(db_path, clock=clock, purge_interval_seconds=60.0)
            repository.reserve("short", 1.0, 1.0)
            clock.advance(5.0)
            repository.reserve("fresh", 60.0, 60.0)
            with closing(sqlite3.connect(db_path)) as conn:
                count = conn.execute("SELECT COUNT(*) FROM keys").fetchone()[0]
        self.assertEqual(count, 2)

    def test_memory_purges_expired_records_of_other_keys(self) -> None:
        clock = FakeClock()
        repository = InMemoryKeyRepository(clock=clock, purge_interval_seconds=60.0)
        self._fill_and_expire(repository, clock)
        self.assertEqual(list(repository._records), ["fresh"])


if __name__ == "__main__":
    unittest.main()
