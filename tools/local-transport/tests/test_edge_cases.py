"""Edge cases ported from the v1 suite: size boundary, deep nesting, expired receipts, restart."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from local_transport.server import MAX_BODY_BYTES
from local_transport.store import LocalTransportStore
from tests.support import MESSAGES, SUBSCRIPTION, HttpServerTestCase, problem_code, sample_event
from tests.test_local_transport import FakeClock


def event_of_exact_size(size_in_bytes: int, filler: str = "x") -> bytes:
    """Serializes a valid event whose UTF-8 body has exactly the requested size."""
    empty = len(json.dumps(sample_event(data=""), ensure_ascii=False).encode("utf-8"))
    count, remainder = divmod(size_in_bytes - empty, len(filler.encode("utf-8")))
    body = json.dumps(sample_event(data=filler * count + "x" * remainder), ensure_ascii=False).encode("utf-8")
    assert len(body) == size_in_bytes
    return body


class TestBodySizeBoundary(HttpServerTestCase):
    def test_body_of_exactly_256_kib_is_accepted_and_readable(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        status, _, _ = self.call("POST", MESSAGES, event_of_exact_size(MAX_BODY_BYTES))
        self.assertEqual(status, 202)
        _, batch, _ = self.call("POST", SUBSCRIPTION + "/reads", {"max": 1})
        self.assertEqual(len(batch["messages"][0]["event"]["data"]), MAX_BODY_BYTES - self._envelope_size())

    def test_one_byte_above_256_kib_is_refused_and_not_stored(self) -> None:
        response = self.call("POST", MESSAGES, event_of_exact_size(MAX_BODY_BYTES + 1))
        self.assertEqual(problem_code(response), (413, "payload-too-large"))
        self.assertEqual(self.call("GET", "/v1/topics")[1], {"topics": []})

    def test_limit_counts_bytes_not_characters(self) -> None:
        within_limit = event_of_exact_size(MAX_BODY_BYTES, filler="\u00e7")
        above_limit = event_of_exact_size(MAX_BODY_BYTES + 1, filler="\u00e7")
        self.assertLess(len(above_limit.decode("utf-8")), MAX_BODY_BYTES // 2 + 1024)
        self.assertEqual(self.call("POST", MESSAGES, within_limit)[0], 202)
        self.assertEqual(problem_code(self.call("POST", MESSAGES, above_limit)), (413, "payload-too-large"))

    @staticmethod
    def _envelope_size() -> int:
        return len(json.dumps(sample_event(data=""), ensure_ascii=False).encode("utf-8"))


class TestHostileBodies(HttpServerTestCase):
    def test_event_nested_too_deep_is_refused_and_the_server_keeps_answering(self) -> None:
        depth = 100_000
        body = b'{"data": ' + b"[" * depth + b"]" * depth + b"}"
        self.assertEqual(problem_code(self.call("POST", MESSAGES, body)), (400, "malformed-body"))
        self.assertEqual(self.call("GET", "/health")[0], 200)

    def test_multibyte_text_is_stored_and_returned_unescaped(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        text = "a\u00e7\u00e3o \u6f22\u5b57 \U0001f600"
        self.call("POST", MESSAGES, sample_event(data={"note": text}))
        _, batch, _ = self.call("POST", SUBSCRIPTION + "/reads", {"max": 1})
        self.assertEqual(batch["messages"][0]["event"]["data"], {"note": text})


class StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "transport.sqlite"
        self.clock = FakeClock()
        self.store = LocalTransportStore(self.db_path, clock=self.clock)
        self.store.subscribe("orders.a", "sub-a", max_deliveries=3, visibility_timeout_seconds=10)

    def read_one(self) -> dict:
        return self.store.read("orders.a", "sub-a", max_messages=1)[0]


class TestExpiredReceipt(StoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store.publish("orders.a", sample_event("evt-1"))
        self.receipt = self.read_one()["receipt"]
        self.clock.advance(10)

    def test_ack_with_an_expired_receipt_is_unknown_and_the_message_returns(self) -> None:
        self.assertEqual(self.store.ack("orders.a", "sub-a", [self.receipt]), {"acked": [], "unknown": [self.receipt]})
        redelivered = self.read_one()
        self.assertEqual((redelivered["event"]["id"], redelivered["deliveries"]), ("evt-1", 2))
        self.assertNotEqual(redelivered["receipt"], self.receipt)

    def test_nack_with_an_expired_receipt_is_unknown_and_buries_nothing(self) -> None:
        result = self.store.nack("orders.a", "sub-a", [self.receipt], permanent=True, reason="late")
        self.assertEqual(result, {"nacked": [], "unknown": [self.receipt]})
        self.assertEqual(self.store.list_dlq("orders.a", "sub-a"), [])

    def test_receipt_of_another_subscription_is_unknown(self) -> None:
        self.store.subscribe("orders.a", "sub-b")
        self.clock.advance(-5)
        self.assertEqual(self.store.ack("orders.a", "sub-b", [self.receipt])["unknown"], [self.receipt])


class TestRestart(StoreTestCase):
    def reopen(self) -> LocalTransportStore:
        return LocalTransportStore(self.db_path, clock=self.clock)

    def test_restart_preserves_pending_in_flight_and_dead_messages(self) -> None:
        for event_id in ("evt-1", "evt-2", "evt-3"):
            self.store.publish("orders.a", sample_event(event_id))
        self.store.nack("orders.a", "sub-a", [self.read_one()["receipt"]], permanent=True, reason="poison")
        in_flight = self.read_one()["receipt"]

        reopened = self.reopen()
        counts = reopened.diagnostics()["subscriptions"][0]
        self.assertEqual((counts["pending"], counts["in_flight"], counts["dead"]), (1, 1, 1))
        self.assertEqual(reopened.list_dlq("orders.a", "sub-a")[0]["reason"], "poison")
        self.assertEqual(reopened.ack("orders.a", "sub-a", [in_flight])["acked"], [in_flight])
        self.assertEqual(reopened.read("orders.a", "sub-a")[0]["event"]["id"], "evt-3")

    def test_counters_are_derived_from_storage_after_a_restart(self) -> None:
        self.store.publish("orders.a", sample_event("evt-1"))
        self.store.publish("orders.b", sample_event("evt-2"))
        self.assertEqual(self.reopen().diagnostics()["published"], 2)


if __name__ == "__main__":
    unittest.main()
