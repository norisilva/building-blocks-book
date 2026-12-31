"""Unit, contract, and HTTP integration tests for idempotency block."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.adapters.outbound.memory_store import InMemoryKeyRepository
from idempotency.adapters.outbound.sqlite_store import SqliteKeyRepository
from idempotency.application.service import IdempotencyService
from idempotency.config.loader import ConfigurationError, load_config, validate_config
from idempotency.domain.errors import (
    AlreadyCompletedError,
    InvalidKeyError,
    InvalidTtlError,
    OwnerMismatchError,
)
from idempotency.domain.models import KeyStatus
from idempotency.domain.policies import KeyPolicy, TtlPolicy

BLOCK_ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class SilentLogger:
    def __init__(self) -> None:
        self.entries: list[tuple[str, str, dict]] = []

    def log(self, level: str, message: str, **fields) -> None:
        self.entries.append((level, message, fields))


class TestIdempotencyDomainAndConfig(unittest.TestCase):
    def test_custom_key_and_ttl_policies(self) -> None:
        kp = KeyPolicy(pattern=r"^[a-z0-9-]+$", max_length=20, namespace_prefix="ns:")
        self.assertEqual(kp.validate_and_qualify("order-1"), "ns:order-1")
        with self.assertRaises(InvalidKeyError):
            kp.validate_and_qualify("INVALID_CHAR!")

        tp = TtlPolicy(default_lease_seconds=15, min_lease_seconds=5, max_lease_seconds=30)
        self.assertEqual(tp.resolve(None, None), (15.0, 86400.0))
        with self.assertRaises(InvalidTtlError):
            tp.resolve(2, None)

    def test_duration_too_large_for_a_float_is_an_invalid_ttl(self) -> None:
        for lease, retention in ((10**400, None), (None, 10**400), (-(10**400), None), (None, -(10**400))):
            with self.subTest(lease=lease is not None, negative=(lease or retention) < 0):
                with self.assertRaises(InvalidTtlError):
                    TtlPolicy().resolve(lease, retention)
        self.assertEqual(TtlPolicy().resolve(30, 60), (30.0, 60.0))

    def test_example_configs_are_valid(self) -> None:
        for example in ("minimal.config.json", "custom.config.json"):
            cfg = load_config(BLOCK_ROOT / "examples" / example, {})
            self.assertIn(cfg.storage.backend, {"sqlite", "memory", "dynamodb"})

    def test_unknown_config_key_fails(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config({"unknown_section": {}})

    def test_dynamodb_requires_table_name(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config({"storage": {"backend": "dynamodb"}})


class TestIdempotencyServiceAndStores(unittest.TestCase):
    def _run_lifecycle(self, repo, clock: FakeClock) -> None:
        svc = IdempotencyService(repo, KeyPolicy(), TtlPolicy(), SilentLogger())
        res = svc.reserve("order-1", lease_seconds=10, retention_seconds=60)
        self.assertTrue(res.created)
        self.assertEqual(res.record.status, KeyStatus.IN_PROGRESS)

        dup = svc.reserve("order-1")
        self.assertFalse(dup.created)
        self.assertEqual(dup.record.status, KeyStatus.IN_PROGRESS)

        with self.assertRaises(OwnerMismatchError):
            svc.complete("order-1", "wrong-owner")

        self.assertTrue(svc.complete("order-1", res.record.owner))
        self.assertFalse(svc.complete("order-1", res.record.owner))

        with self.assertRaises(AlreadyCompletedError):
            svc.release("order-1", res.record.owner)

        clock.advance(61)
        recreated = svc.reserve("order-1", lease_seconds=10, retention_seconds=60)
        self.assertTrue(recreated.created)
        self.assertTrue(svc.release("order-1", recreated.record.owner))

    def test_memory_repository_lifecycle(self) -> None:
        clock = FakeClock()
        self._run_lifecycle(InMemoryKeyRepository(clock=clock), clock)

    def test_sqlite_repository_lifecycle(self) -> None:
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            repo = SqliteKeyRepository(Path(tmp) / "keys.sqlite", clock=clock)
            self._run_lifecycle(repo, clock)


class TestIdempotencyHttp(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = SilentLogger()
        svc = IdempotencyService(InMemoryKeyRepository(), KeyPolicy(), TtlPolicy(), self.logger)
        self.server = IdempotencyHttpServer(("127.0.0.1", 0), svc, self.logger)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _call(self, method: str, path: str, body: dict | None = None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=5) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None), dict(resp.headers)
        except urllib.error.HTTPError as err:
            with err:
                raw = err.read()
                return err.code, (json.loads(raw) if raw else None), dict(err.headers)

    def test_reserve_conflict_complete_and_health(self) -> None:
        status, body, _ = self._call("PUT", "/v1/keys/order:100", {"lease_seconds": 30, "retention_seconds": 120})
        self.assertEqual(status, 201)
        owner = body["owner"]

        status, _, headers = self._call("PUT", "/v1/keys/order:100", {})
        self.assertEqual(status, 409)
        self.assertIn("Retry-After", headers)

        status, _, _ = self._call("POST", "/v1/keys/order:100/completion", {"owner": owner})
        self.assertEqual(status, 204)

        status, body, _ = self._call("PUT", "/v1/keys/order:100", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "completed")

        status, health, _ = self._call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["counters"]["reservations"], 1)
        self.assertEqual(health["counters"]["completions"], 1)


if __name__ == "__main__":
    unittest.main()
