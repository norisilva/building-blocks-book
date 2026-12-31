"""SQLite storage engine for topics, subscriptions, visibility leases, and DLQ."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


STORAGE_WAIT_SECONDS = 2.0  # total per call: internal queue plus a lock held by another program


class SubscriptionNotFoundError(Exception):
    """Raised when a subscription does not exist."""


class DlqMessageNotFoundError(Exception):
    """Raised when a DLQ position does not exist."""


class StorageUnavailableError(Exception):
    """Raised when SQLite storage cannot be accessed."""


def utc_now_iso(timestamp: float | None = None) -> str:
    value = time.time() if timestamp is None else timestamp
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LocalTransportStore:
    """Thread-safe SQLite store implementing at-least-once topic and subscription semantics."""

    def __init__(self, db_path: Path, clock=time.time) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._closed = False
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_path.touch()
        except OSError as exc:
            raise StorageUnavailableError("Unable to initialize transport database") from exc
        self._uri = f"{db_path.resolve().as_uri()}?mode=rw"
        with self._transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    topic TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    event_json TEXT NOT NULL,
                    published_at REAL NOT NULL,
                    PRIMARY KEY (topic, position)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    topic TEXT NOT NULL,
                    name TEXT NOT NULL,
                    max_deliveries INTEGER NOT NULL,
                    visibility_timeout_seconds REAL NOT NULL,
                    PRIMARY KEY (topic, name)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deliveries (
                    topic TEXT NOT NULL,
                    subscription TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    deliveries INTEGER NOT NULL DEFAULT 0,
                    available_at REAL NOT NULL,
                    receipt TEXT,
                    visible_until REAL,
                    dead_at REAL,
                    dead_reason TEXT,
                    PRIMARY KEY (topic, subscription, position)
                )
                """
            )

    @contextmanager
    def _transaction(self):
        """One budget covers the internal queue and the file lock, so waits never add up."""
        deadline = time.monotonic() + STORAGE_WAIT_SECONDS
        if not self._lock.acquire(timeout=STORAGE_WAIT_SECONDS):
            raise StorageUnavailableError("Timed out waiting for transport storage")
        try:
            if self._closed:
                raise StorageUnavailableError("Transport storage is closed")
            remaining = max(deadline - time.monotonic(), 0.0)
            with closing(
                sqlite3.connect(self._uri, uri=True, isolation_level=None, timeout=remaining)
            ) as conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
        except sqlite3.Error as exc:
            raise StorageUnavailableError(str(exc)) from exc
        finally:
            self._lock.release()

    def close(self) -> None:
        """Refuses further calls and wakes long polls; each call owns its connection, so none leaks."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def publish(self, topic: str, event: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(event, ensure_ascii=False, allow_nan=False)
        now = self._clock()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 FROM messages WHERE topic = ?",
                (topic,),
            ).fetchone()
            position = int(row[0])
            conn.execute(
                "INSERT INTO messages (topic, position, event_json, published_at) VALUES (?, ?, ?, ?)",
                (topic, position, payload, now),
            )
            subs = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM subscriptions WHERE topic = ?", (topic,)
                ).fetchall()
            ]
            for sub in subs:
                conn.execute(
                    """
                    INSERT INTO deliveries (topic, subscription, position, deliveries, available_at)
                    VALUES (?, ?, ?, 0, ?)
                    """,
                    (topic, sub, position, now),
                )
        with self._condition:
            self._condition.notify_all()
        return {"topic": topic, "position": position, "subscriptions": len(subs)}

    def subscribe(
        self,
        topic: str,
        subscription: str,
        max_deliveries: int = 5,
        visibility_timeout_seconds: float = 30.0,
    ) -> tuple[bool, dict[str, Any]]:
        with self._transaction() as conn:
            existing = conn.execute(
                "SELECT 1 FROM subscriptions WHERE topic = ? AND name = ?",
                (topic, subscription),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET max_deliveries = ?, visibility_timeout_seconds = ?
                    WHERE topic = ? AND name = ?
                    """,
                    (max_deliveries, visibility_timeout_seconds, topic, subscription),
                )
                created = False
            else:
                conn.execute(
                    """
                    INSERT INTO subscriptions (topic, name, max_deliveries, visibility_timeout_seconds)
                    VALUES (?, ?, ?, ?)
                    """,
                    (topic, subscription, max_deliveries, visibility_timeout_seconds),
                )
                created = True
        return created, {
            "topic": topic,
            "subscription": subscription,
            "max_deliveries": max_deliveries,
            "visibility_timeout_seconds": visibility_timeout_seconds,
        }

    def read(
        self,
        topic: str,
        subscription: str,
        max_messages: int = 10,
        wait_seconds: float = 0.0,
    ) -> list[dict[str, Any]]:
        deadline = time.monotonic() + wait_seconds
        while True:
            batch = self._read_once(topic, subscription, max_messages)
            if batch or wait_seconds <= 0:
                return batch
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            with self._condition:
                self._condition.wait(timeout=min(remaining, 0.25))

    def _read_once(self, topic: str, subscription: str, max_messages: int) -> list[dict[str, Any]]:
        now = self._clock()
        with self._transaction() as conn:
            sub_row = conn.execute(
                """
                SELECT max_deliveries, visibility_timeout_seconds
                FROM subscriptions
                WHERE topic = ? AND name = ?
                """,
                (topic, subscription),
            ).fetchone()
            if sub_row is None:
                raise SubscriptionNotFoundError(f"Subscription {subscription} not found on topic {topic}")
            max_deliveries, visibility = int(sub_row[0]), float(sub_row[1])

            # Release expired leases back to available or move exhausted ones to DLQ
            expired = conn.execute(
                """
                SELECT position, deliveries
                FROM deliveries
                WHERE topic = ? AND subscription = ? AND dead_at IS NULL
                  AND receipt IS NOT NULL AND visible_until <= ?
                """,
                (topic, subscription, now),
            ).fetchall()
            for position, deliveries in expired:
                if deliveries >= max_deliveries:
                    conn.execute(
                        """
                        UPDATE deliveries
                        SET receipt = NULL, visible_until = NULL, dead_at = ?, dead_reason = ?
                        WHERE topic = ? AND subscription = ? AND position = ?
                        """,
                        (now, "delivery limit exceeded", topic, subscription, position),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE deliveries
                        SET receipt = NULL, visible_until = NULL, available_at = ?
                        WHERE topic = ? AND subscription = ? AND position = ?
                        """,
                        (now, topic, subscription, position),
                    )

            # Move any available exhausted messages to DLQ
            conn.execute(
                """
                UPDATE deliveries
                SET dead_at = ?, dead_reason = ?
                WHERE topic = ? AND subscription = ? AND dead_at IS NULL
                  AND receipt IS NULL AND deliveries >= ? AND available_at <= ?
                """,
                (now, "delivery limit exceeded", topic, subscription, max_deliveries, now),
            )

            rows = conn.execute(
                """
                SELECT d.position, d.deliveries, m.event_json
                FROM deliveries d
                JOIN messages m ON m.topic = d.topic AND m.position = d.position
                WHERE d.topic = ? AND d.subscription = ? AND d.dead_at IS NULL
                  AND d.receipt IS NULL AND d.available_at <= ?
                ORDER BY d.position ASC
                LIMIT ?
                """,
                (topic, subscription, now, max_messages),
            ).fetchall()

            result: list[dict[str, Any]] = []
            for position, deliveries, event_json in rows:
                new_deliveries = deliveries + 1
                receipt = f"rcpt-{secrets.token_hex(12)}"
                conn.execute(
                    """
                    UPDATE deliveries
                    SET deliveries = ?, receipt = ?, visible_until = ?
                    WHERE topic = ? AND subscription = ? AND position = ?
                    """,
                    (new_deliveries, receipt, now + visibility, topic, subscription, position),
                )
                result.append(
                    {
                        "receipt": receipt,
                        "deliveries": new_deliveries,
                        "event": json.loads(event_json),
                    }
                )
            return result

    def ack(self, topic: str, subscription: str, receipts: list[str]) -> dict[str, list[str]]:
        now = self._clock()
        acked: list[str] = []
        unknown: list[str] = []
        with self._transaction() as conn:
            self._ensure_subscription(conn, topic, subscription)
            for receipt in receipts:
                cur = conn.execute(
                    """
                    DELETE FROM deliveries
                    WHERE topic = ? AND subscription = ? AND receipt = ?
                      AND dead_at IS NULL AND visible_until > ?
                    """,
                    (topic, subscription, receipt, now),
                )
                if cur.rowcount == 1:
                    acked.append(receipt)
                else:
                    unknown.append(receipt)
        return {"acked": acked, "unknown": unknown}

    def nack(
        self,
        topic: str,
        subscription: str,
        receipts: list[str],
        delay_seconds: float = 0.0,
        permanent: bool = False,
        reason: str = "",
    ) -> dict[str, list[str]]:
        now = self._clock()
        nacked: list[str] = []
        unknown: list[str] = []
        with self._transaction() as conn:
            sub_row = conn.execute(
                "SELECT max_deliveries FROM subscriptions WHERE topic = ? AND name = ?",
                (topic, subscription),
            ).fetchone()
            if sub_row is None:
                raise SubscriptionNotFoundError(f"Subscription {subscription} not found on topic {topic}")
            max_deliveries = int(sub_row[0])

            for receipt in receipts:
                row = conn.execute(
                    """
                    SELECT position, deliveries
                    FROM deliveries
                    WHERE topic = ? AND subscription = ? AND receipt = ?
                      AND dead_at IS NULL AND visible_until > ?
                    """,
                    (topic, subscription, receipt, now),
                ).fetchone()
                if row is None:
                    unknown.append(receipt)
                    continue
                position, deliveries = int(row[0]), int(row[1])
                if permanent or deliveries >= max_deliveries:
                    final_reason = (reason or "permanent rejection")[:200] if permanent else "delivery limit exceeded"
                    conn.execute(
                        """
                        UPDATE deliveries
                        SET receipt = NULL, visible_until = NULL, dead_at = ?, dead_reason = ?
                        WHERE topic = ? AND subscription = ? AND position = ?
                        """,
                        (now, final_reason, topic, subscription, position),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE deliveries
                        SET receipt = NULL, visible_until = NULL, available_at = ?
                        WHERE topic = ? AND subscription = ? AND position = ?
                        """,
                        (now + delay_seconds, topic, subscription, position),
                    )
                nacked.append(receipt)
        with self._condition:
            self._condition.notify_all()
        return {"nacked": nacked, "unknown": unknown}

    def extend(
        self, topic: str, subscription: str, receipts: list[str], visibility_timeout_seconds: float
    ) -> dict[str, list[str]]:
        """Moves the deadline of each live lease to that many seconds from now; no delivery is spent."""
        now = self._clock()
        extended: list[str] = []
        expired: list[str] = []
        with self._transaction() as conn:
            self._ensure_subscription(conn, topic, subscription)
            for receipt in receipts:
                cur = conn.execute(
                    """
                    UPDATE deliveries
                    SET visible_until = ?
                    WHERE topic = ? AND subscription = ? AND receipt = ?
                      AND dead_at IS NULL AND visible_until > ?
                    """,
                    (now + visibility_timeout_seconds, topic, subscription, receipt, now),
                )
                (extended if cur.rowcount == 1 else expired).append(receipt)
        return {"extended": extended, "expired": expired}

    def list_dlq(self, topic: str, subscription: str, max_messages: int = 50) -> list[dict[str, Any]]:
        with self._transaction() as conn:
            self._ensure_subscription(conn, topic, subscription)
            rows = conn.execute(
                """
                SELECT d.position, d.deliveries, d.dead_reason, d.dead_at, m.event_json
                FROM deliveries d
                JOIN messages m ON m.topic = d.topic AND m.position = d.position
                WHERE d.topic = ? AND d.subscription = ? AND d.dead_at IS NOT NULL
                ORDER BY d.position ASC
                LIMIT ?
                """,
                (topic, subscription, max_messages),
            ).fetchall()
            return [
                {
                    "position": int(position),
                    "deliveries": int(deliveries),
                    "reason": dead_reason or "",
                    "dead_at": utc_now_iso(float(dead_at)),
                    "event": json.loads(event_json),
                }
                for position, deliveries, dead_reason, dead_at, event_json in rows
            ]

    def requeue_dlq(self, topic: str, subscription: str, position: int) -> None:
        now = self._clock()
        with self._transaction() as conn:
            self._ensure_subscription(conn, topic, subscription)
            cur = conn.execute(
                """
                UPDATE deliveries
                SET deliveries = 0, available_at = ?, receipt = NULL, visible_until = NULL,
                    dead_at = NULL, dead_reason = NULL
                WHERE topic = ? AND subscription = ? AND position = ? AND dead_at IS NOT NULL
                """,
                (now, topic, subscription, position),
            )
            if cur.rowcount != 1:
                raise DlqMessageNotFoundError(f"Position {position} not in DLQ")
        with self._condition:
            self._condition.notify_all()

    def diagnostics(self) -> dict[str, Any]:
        now = self._clock()
        with self._transaction() as conn:
            topic_rows = conn.execute(
                "SELECT topic, COUNT(*) FROM messages GROUP BY topic ORDER BY topic ASC"
            ).fetchall()
            topics_map: dict[str, dict[str, Any]] = {
                topic: {"topic": topic, "messages": int(count), "subscriptions": []}
                for topic, count in topic_rows
            }
            sub_rows = conn.execute(
                "SELECT topic, name FROM subscriptions ORDER BY topic ASC, name ASC"
            ).fetchall()
            all_subs: list[dict[str, Any]] = []
            total_dlq = 0
            for topic, name in sub_rows:
                topics_map.setdefault(topic, {"topic": topic, "messages": 0, "subscriptions": []})
                pending = conn.execute(
                    """
                    SELECT COUNT(*) FROM deliveries
                    WHERE topic = ? AND subscription = ? AND dead_at IS NULL
                      AND (receipt IS NULL OR visible_until <= ?)
                    """,
                    (topic, name, now),
                ).fetchone()[0]
                in_flight = conn.execute(
                    """
                    SELECT COUNT(*) FROM deliveries
                    WHERE topic = ? AND subscription = ? AND dead_at IS NULL
                      AND receipt IS NOT NULL AND visible_until > ?
                    """,
                    (topic, name, now),
                ).fetchone()[0]
                dead = conn.execute(
                    """
                    SELECT COUNT(*) FROM deliveries
                    WHERE topic = ? AND subscription = ? AND dead_at IS NOT NULL
                    """,
                    (topic, name),
                ).fetchone()[0]
                total_dlq += int(dead)
                entry = {
                    "topic": topic,
                    "subscription": name,
                    "pending": int(pending),
                    "in_flight": int(in_flight),
                    "dead": int(dead),
                }
                all_subs.append(entry)
                topics_map[topic]["subscriptions"].append(
                    {
                        "subscription": name,
                        "pending": int(pending),
                        "in_flight": int(in_flight),
                        "dead": int(dead),
                    }
                )
            return {
                "published": sum(int(count) for _, count in topic_rows),
                "dead": total_dlq,
                "subscriptions": all_subs,
                "topics": list(topics_map.values()),
            }

    @staticmethod
    def _ensure_subscription(conn: sqlite3.Connection, topic: str, subscription: str) -> None:
        exists = conn.execute(
            "SELECT 1 FROM subscriptions WHERE topic = ? AND name = ?",
            (topic, subscription),
        ).fetchone()
        if exists is None:
            raise SubscriptionNotFoundError(f"Subscription {subscription} not found on topic {topic}")
