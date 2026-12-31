"""Tests for local-transport store and HTTP server."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from local_transport.server import TransportServer
from local_transport.store import LocalTransportStore


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def sample_event(event_id: str = "evt-1") -> dict:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": "urn:system:channel-a",
        "type": "example.order.received.v1",
        "time": "2030-01-15T12:00:00Z",
        "datacontenttype": "application/json",
        "data": {"order_id": event_id, "amount_cents": 1000},
    }


class TestLocalTransportStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.store = LocalTransportStore(Path(self._tmp.name) / "transport.sqlite", clock=self.clock)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_publish_subscribe_read_ack_flow(self) -> None:
        created, sub = self.store.subscribe("orders.in", "sub-a", max_deliveries=3, visibility_timeout_seconds=10)
        self.assertTrue(created)
        self.assertEqual(sub["max_deliveries"], 3)

        pub = self.store.publish("orders.in", sample_event("e-1"))
        self.assertEqual(pub["subscriptions"], 1)

        msgs = self.store.read("orders.in", "sub-a", max_messages=5)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["deliveries"], 1)

        ack = self.store.ack("orders.in", "sub-a", [msgs[0]["receipt"]])
        self.assertEqual(ack["acked"], [msgs[0]["receipt"]])
        self.assertEqual(self.store.read("orders.in", "sub-a"), [])

    def test_nack_with_delay_and_dlq_requeue(self) -> None:
        self.store.subscribe("orders.in", "sub-a", max_deliveries=2, visibility_timeout_seconds=10)
        self.store.publish("orders.in", sample_event("e-2"))

        first = self.store.read("orders.in", "sub-a")[0]
        self.store.nack("orders.in", "sub-a", [first["receipt"]], delay_seconds=5)
        self.assertEqual(self.store.read("orders.in", "sub-a"), [])

        self.clock.advance(6)
        second = self.store.read("orders.in", "sub-a")[0]
        self.assertEqual(second["deliveries"], 2)
        self.store.nack("orders.in", "sub-a", [second["receipt"]], permanent=False)

        dlq = self.store.list_dlq("orders.in", "sub-a")
        self.assertEqual(len(dlq), 1)
        self.assertEqual(dlq[0]["reason"], "delivery limit exceeded")

        self.store.requeue_dlq("orders.in", "sub-a", dlq[0]["position"])
        self.assertEqual(self.store.list_dlq("orders.in", "sub-a"), [])
        requeued = self.store.read("orders.in", "sub-a")
        self.assertEqual(len(requeued), 1)
        self.assertEqual(requeued[0]["deliveries"], 1)

    def test_permanent_nack_moves_immediately_to_dlq(self) -> None:
        self.store.subscribe("orders.in", "sub-a", max_deliveries=5, visibility_timeout_seconds=10)
        self.store.publish("orders.in", sample_event("e-3"))
        msg = self.store.read("orders.in", "sub-a")[0]
        self.store.nack("orders.in", "sub-a", [msg["receipt"]], permanent=True, reason="missing field")
        dlq = self.store.list_dlq("orders.in", "sub-a")
        self.assertEqual(len(dlq), 1)
        self.assertEqual(dlq[0]["reason"], "missing field")


class TestLocalTransportHttp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        store = LocalTransportStore(Path(self._tmp.name) / "http.sqlite")
        self.server = TransportServer(("127.0.0.1", 0), store)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _call(self, method: str, path: str, body: dict | None = None, content_type: str = "application/json"):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": content_type},
            method=method,
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=5) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)

    def test_http_end_to_end(self) -> None:
        status, health = self._call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ready"])

        status, _ = self._call("PUT", "/v1/topics/orders.a/subscriptions/ing-1", {"max_deliveries": 3})
        self.assertEqual(status, 201)

        status, pub = self._call(
            "POST",
            "/v1/topics/orders.a/messages",
            sample_event("h-1"),
            content_type="application/cloudevents+json",
        )
        self.assertEqual(status, 202)
        self.assertEqual(pub["subscriptions"], 1)

        status, batch = self._call("POST", "/v1/topics/orders.a/subscriptions/ing-1/reads", {"max": 5})
        self.assertEqual(status, 200)
        self.assertEqual(len(batch["messages"]), 1)

        receipt = batch["messages"][0]["receipt"]
        status, ack = self._call("POST", "/v1/topics/orders.a/subscriptions/ing-1/acks", {"receipts": [receipt]})
        self.assertEqual(status, 200)
        self.assertEqual(ack["acked"], [receipt])


if __name__ == "__main__":
    unittest.main()
