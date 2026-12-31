"""Edge cases over HTTP with the SQLite store: limits, expiry races, concurrency and storage loss."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.adapters.outbound.sqlite_store import SqliteKeyRepository
from idempotency.application.service import IdempotencyService
from idempotency.domain.policies import KeyPolicy, TtlPolicy

MAX_BODY_BYTES = 64
PROBLEM_PREFIX = "urn:block:idempotency:error:"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_700_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class NullLogger:
    def log(self, level: str, message: str, **fields: object) -> None:
        return


class SqliteHttpCase(unittest.TestCase):
    max_body_bytes = MAX_BODY_BYTES

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "keys.sqlite"
        self.clock = FakeClock()
        self.port = self.start_server()

    def start_server(self) -> int:
        repository = SqliteKeyRepository(self.db_path, timeout_seconds=0.3, clock=self.clock)
        service = IdempotencyService(repository, KeyPolicy(), TtlPolicy(), NullLogger())
        server = IdempotencyHttpServer(("127.0.0.1", 0), service, NullLogger(), max_body_bytes=self.max_body_bytes)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def call(self, method: str, path: str, body: Any = None, port: int | None = None) -> tuple[int, Any]:
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode("utf-8")
        connection = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=10)
        try:
            connection.request(method, path, body=data)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
        finally:
            connection.close()

    def reserve(self, key: str, **durations: float) -> str:
        status, body = self.call("PUT", f"/v1/keys/{key}", durations)
        self.assertEqual(status, 201)
        return body["owner"]

    def assert_problem(self, response: tuple[int, Any], status: int, code: str) -> None:
        self.assertEqual((response[0], response[1]["type"]), (status, PROBLEM_PREFIX + code))


class TestBodyLimits(SqliteHttpCase):
    def test_limit_is_counted_in_bytes_not_characters(self) -> None:
        padding = MAX_BODY_BYTES - len('{"owner":""}'.encode("utf-8"))
        at_limit = ('{"owner":"' + "a" * padding + '"}').encode("utf-8")
        multibyte = ('{"owner":"' + "\u00e7" * padding + '"}').encode("utf-8")
        self.assertEqual((len(at_limit), len(multibyte.decode("utf-8"))), (MAX_BODY_BYTES, MAX_BODY_BYTES))
        self.assert_problem(self.call("POST", "/v1/keys/order-1/completion", at_limit), 404, "not-found")
        self.assert_problem(self.call("POST", "/v1/keys/order-1/completion", multibyte), 413, "payload-too-large")

    def test_body_shorter_than_declared_is_malformed(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.putrequest("PUT", "/v1/keys/order-1")
        connection.putheader("Content-Length", "20")
        connection.endheaders(b"{}")
        connection.sock.shutdown(1)
        response = connection.getresponse()
        self.assertEqual((response.status, json.loads(response.read())["type"]), (400, PROBLEM_PREFIX + "malformed-body"))


class TestDeeplyNestedBody(SqliteHttpCase):
    max_body_bytes = 1_000_000

    def test_deep_nesting_is_malformed_and_the_server_keeps_answering(self) -> None:
        depth = 100_000
        nested = (b'{"a":' * depth) + b"1" + (b"}" * depth)
        for body in (nested, b"[" * depth + b"]" * depth):
            self.assert_problem(self.call("PUT", "/v1/keys/order-1", body), 400, "malformed-body")
        self.assertEqual(self.call("GET", "/health")[0], 200)


class TestExpiry(SqliteHttpCase):
    def test_expired_lease_can_be_reserved_again(self) -> None:
        self.reserve("order-1", lease_seconds=10)
        self.assert_problem(self.call("PUT", "/v1/keys/order-1", {}), 409, "key-in-progress")
        self.clock.advance(10)
        self.reserve("order-1")

    def test_owner_that_lost_the_lease_cannot_touch_the_next_reservation(self) -> None:
        late_owner = self.reserve("order-1", lease_seconds=10)
        self.clock.advance(11)
        current_owner = self.reserve("order-1", lease_seconds=10)
        self.assert_problem(self.call("POST", "/v1/keys/order-1/completion", {"owner": late_owner}), 409, "owner-mismatch")
        self.assert_problem(self.call("DELETE", f"/v1/keys/order-1?owner={late_owner}"), 409, "owner-mismatch")
        self.assertEqual(self.call("POST", "/v1/keys/order-1/completion", {"owner": current_owner})[0], 204)

    def test_completing_an_expired_lease_is_not_found(self) -> None:
        owner = self.reserve("order-1", lease_seconds=10)
        self.clock.advance(11)
        self.assert_problem(self.call("POST", "/v1/keys/order-1/completion", {"owner": owner}), 404, "not-found")
        self.assert_problem(self.call("GET", "/v1/keys/order-1"), 404, "not-found")

    def test_retention_counts_from_the_completion(self) -> None:
        owner = self.reserve("order-1", lease_seconds=30, retention_seconds=100)
        self.clock.advance(20)
        self.call("POST", "/v1/keys/order-1/completion", {"owner": owner})
        self.clock.advance(99)
        self.assertEqual(self.call("PUT", "/v1/keys/order-1", {})[0], 200)
        self.clock.advance(1)
        self.reserve("order-1")

    def test_completing_twice_is_accepted_and_counted_once(self) -> None:
        owner = self.reserve("order-1")
        for _ in range(2):
            self.assertEqual(self.call("POST", "/v1/keys/order-1/completion", {"owner": owner})[0], 204)
        self.assertEqual(self.call("GET", "/health")[1]["counters"]["completions"], 1)


class TestConcurrencyAndDurability(SqliteHttpCase):
    def test_twenty_simultaneous_reservations_have_a_single_winner(self) -> None:
        with ThreadPoolExecutor(max_workers=20) as pool:
            statuses = list(pool.map(lambda _: self.call("PUT", "/v1/keys/order-1", {})[0], range(20)))
        self.assertEqual(sorted(statuses), [201] + [409] * 19)

    def test_keys_do_not_interfere(self) -> None:
        self.reserve("order-1")
        self.reserve("order-2")

    def test_state_survives_a_restart(self) -> None:
        owner = self.reserve("order-1")
        self.call("POST", "/v1/keys/order-1/completion", {"owner": owner})
        self.reserve("order-2")
        restarted = self.start_server()
        self.assertEqual(self.call("PUT", "/v1/keys/order-1", {}, port=restarted)[0], 200)
        self.assert_problem(self.call("PUT", "/v1/keys/order-2", {}, port=restarted), 409, "key-in-progress")


class TestStorageFileLost(SqliteHttpCase):
    def test_deleted_file_is_an_outage_not_a_silent_empty_store(self) -> None:
        self.reserve("order-1")
        self.db_path.unlink()
        self.assert_problem(self.call("PUT", "/v1/keys/order-1", {}), 503, "storage-unavailable")
        status, health = self.call("GET", "/health")
        self.assertEqual((status, health["status"]), (503, "unavailable"))
        self.assertFalse(self.db_path.exists())

    def test_unreadable_file_is_an_outage_and_service_recovers_when_it_returns(self) -> None:
        self.reserve("order-1")
        healthy = self.db_path.read_bytes()
        self.db_path.write_bytes(b"this is not a database" * 100)
        self.assert_problem(self.call("GET", "/v1/keys/order-1"), 503, "storage-unavailable")
        self.assertEqual(self.call("GET", "/health")[0], 503)
        self.db_path.write_bytes(healthy)
        self.assertEqual(self.call("GET", "/v1/keys/order-1")[0], 200)
        self.assertEqual(self.call("GET", "/health")[0], 200)


if __name__ == "__main__":
    unittest.main()
