"""Slow or incomplete request bodies and a SQLite file locked by another program."""

from __future__ import annotations

import socket
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from local_transport.server import TransportRequestHandler
from tests.support import MESSAGES, SUBSCRIPTION, HttpServerTestCase, problem_code, sample_event


def status_line(response: bytes) -> bytes:
    return response.partition(b"\r\n")[0]


class TestRequestBodyDeadline(HttpServerTestCase):
    def _drip_until_answered(self, connection: socket.socket, give_up_after: float) -> tuple[bytes, float]:
        """Sends one byte every 0.1 s, so no single socket read ever times out; returns the full answer."""
        connection.settimeout(0.1)
        started = time.monotonic()
        response = b""
        while not response and time.monotonic() - started < give_up_after:
            connection.sendall(b" ")
            try:
                response = connection.recv(4096)
            except TimeoutError:
                pass
        elapsed = time.monotonic() - started
        connection.settimeout(5)
        while chunk := connection.recv(4096):
            response += chunk
        return response, elapsed

    def test_default_total_deadline_is_ten_seconds(self) -> None:
        self.assertEqual(TransportRequestHandler.body_deadline_seconds, 10)

    def test_slow_drip_body_is_cut_by_the_total_deadline(self) -> None:
        self.call("PUT", SUBSCRIPTION, {"max_deliveries": 7})
        with mock.patch.object(TransportRequestHandler, "body_deadline_seconds", 0.5), \
                socket.create_connection(("127.0.0.1", self.port), timeout=15) as connection:
            connection.sendall(
                b"PUT %s HTTP/1.1\r\nHost: x\r\nContent-Length: 2000\r\n\r\n" % SUBSCRIPTION.encode("ascii")
            )
            response, elapsed = self._drip_until_answered(connection, give_up_after=5)
        self.assertIn(b" 400 ", status_line(response))
        self.assertIn(b"application/problem+json", response)
        self.assertIn(b"malformed-body", response)
        self.assertLess(elapsed, 3)
        self.assertEqual(self.call("PUT", SUBSCRIPTION)[1]["max_deliveries"], 5, "PUT without body resets")

    def test_slow_drip_of_an_oversized_body_is_cut_by_the_total_deadline(self) -> None:
        with mock.patch.object(TransportRequestHandler, "body_deadline_seconds", 0.5), \
                socket.create_connection(("127.0.0.1", self.port), timeout=15) as connection:
            connection.sendall(
                b"POST %s HTTP/1.1\r\nHost: x\r\nContent-Length: 300000\r\n\r\n" % MESSAGES.encode("ascii")
            )
            response, elapsed = self._drip_until_answered(connection, give_up_after=5)
        self.assertIn(b" 413 ", status_line(response))
        self.assertLess(elapsed, 3)

    def test_content_length_above_the_limit_answers_413_without_waiting_for_the_body(self) -> None:
        for announced in (262_145, 999_999_999_999):
            with self.subTest(announced=announced), \
                    socket.create_connection(("127.0.0.1", self.port), timeout=15) as connection:
                started = time.monotonic()
                connection.sendall(
                    b"POST %s HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n"
                    % (MESSAGES.encode("ascii"), announced)
                )
                first_bytes = connection.recv(4096)
                answered_after = time.monotonic() - started
                self.assertIn(b" 413 ", status_line(first_bytes))
                self.assertLess(answered_after, 1.0)
                response = first_bytes
                while chunk := connection.recv(4096):
                    response += chunk
                self.assertLess(time.monotonic() - started, 3.0, "the connection stayed open")
                self.assertIn(b"payload-too-large", response)
                self.assertIn(b"Connection: close", response)

    def test_body_shorter_than_announced_does_not_change_the_subscription(self) -> None:
        self.call("PUT", SUBSCRIPTION, {"max_deliveries": 7, "visibility_timeout_seconds": 9})
        for sent in (b"", b"{}"):
            with self.subTest(sent=sent), \
                    socket.create_connection(("127.0.0.1", self.port), timeout=15) as connection:
                connection.sendall(
                    b"PUT %s HTTP/1.1\r\nHost: x\r\nContent-Length: 20\r\n\r\n%s"
                    % (SUBSCRIPTION.encode("ascii"), sent)
                )
                connection.shutdown(socket.SHUT_WR)
                self.assertIn(b" 400 ", connection.makefile("rb").readline())
        with sqlite3.connect(self.db_path) as database:
            stored = database.execute(
                "SELECT max_deliveries, visibility_timeout_seconds FROM subscriptions"
            ).fetchone()
        database.close()
        self.assertEqual(stored, (7, 9.0))

    def test_connection_is_closed_after_an_incomplete_body(self) -> None:
        with mock.patch.object(TransportRequestHandler, "body_deadline_seconds", 0.3), \
                socket.create_connection(("127.0.0.1", self.port), timeout=15) as connection:
            connection.sendall(
                b"PUT %s HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n\r\n{" % SUBSCRIPTION.encode("ascii")
            )
            received = b""
            while chunk := connection.recv(4096):
                received += chunk
        self.assertIn(b" 400 ", status_line(received))
        self.assertIn(b"connection: close", received.lower())


class TestLockedDatabase(HttpServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.foreign = sqlite3.connect(self.db_path, isolation_level=None)
        self.addCleanup(self.foreign.close)

    def test_health_reports_the_write_lock_with_a_health_shaped_body(self) -> None:
        self.foreign.execute("BEGIN IMMEDIATE")
        self.assertEqual(problem_code(self.call("POST", MESSAGES, sample_event())), (503, "storage-unavailable"))
        status, health, headers = self.call("GET", "/health")
        self.assertEqual(status, 503)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(
            {key: health[key] for key in ("block", "status", "ready", "dependencies")},
            {
                "block": "local-transport",
                "status": "unavailable",
                "ready": False,
                "dependencies": {"storage": "unavailable"},
            },
        )
        self.assertIn("version", health)
        self.foreign.execute("ROLLBACK")
        status, health, _ = self.call("GET", "/health")
        self.assertEqual((status, health["status"], health["dependencies"]), (200, "ok", {"storage": "ok"}))

    def test_concurrent_requests_do_not_add_up_their_waits(self) -> None:
        self.foreign.execute("BEGIN IMMEDIATE")

        def publish(_: int) -> tuple[int, float]:
            started = time.monotonic()
            return self.call("POST", MESSAGES, sample_event())[0], time.monotonic() - started

        with ThreadPoolExecutor(12) as executor:
            answers = list(executor.map(publish, range(12)))
        self.assertEqual({status for status, _ in answers}, {503})
        self.assertLess(max(duration for _, duration in answers), 7)

    def test_long_poll_readers_do_not_block_writers_while_waiting(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        with ThreadPoolExecutor(1) as executor:
            pending = executor.submit(self.call, "POST", SUBSCRIPTION + "/reads", {"wait_seconds": 5})
            time.sleep(0.3)
            started = time.monotonic()
            self.assertEqual(self.call("POST", MESSAGES, sample_event("late"))[0], 202)
            self.assertLess(time.monotonic() - started, 2)
            status, batch, _ = pending.result(timeout=10)
        self.assertEqual((status, [m["event"]["id"] for m in batch["messages"]]), (200, ["late"]))


if __name__ == "__main__":
    unittest.main()
