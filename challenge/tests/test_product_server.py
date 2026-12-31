"""The skeleton product over HTTP, with the decision function replaced by the test."""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

SKELETON = Path(__file__).resolve().parents[1] / "skeleton"
if str(SKELETON) not in sys.path:
    sys.path.insert(0, str(SKELETON))

from product import server as product_server  # noqa: E402
from product.decision import Decision  # noqa: E402

DEADLINE = 30


def order(**changes: Any) -> dict[str, Any]:
    return {
        "order_id": "order-0001",
        "amount_cents": 12500,
        "origin_channel": "channel-a",
        "contact": {"email": "person@example.com", "phone": None},
        **changes,
    }


def event(data: Any) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": "event-1",
        "source": "urn:example:ingestion",
        "type": "example.analysis.requested.v1",
        "correlationid": "correlation-1",
        "data": data,
    }


def without(mapping: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in mapping.items() if name != key}


def request(port: int, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=DEADLINE)
    try:
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type"), json.loads(response.read())
    finally:
        connection.close()


class TestProductServer(unittest.TestCase):
    def setUp(self) -> None:
        self.received: list[dict[str, Any]] = []
        self.logs: list[dict[str, Any]] = []
        self.result: Any = Decision(approved=True, reason="within limit")
        for name, replacement in (("decide", self.decide), ("log_json", self.log)):
            patcher = mock.patch.object(product_server, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = product_server.ProductServer(("127.0.0.1", 0), product_server.ProductHandler)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, DEADLINE)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def decide(self, received: dict[str, Any]) -> Any:
        self.received.append(received)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def log(self, level: str, message: str, **fields: Any) -> None:
        self.logs.append({"level": level, "message": message, **fields})

    def send(self, body: Any):
        return request(
            self.port, "POST", "/v1/events", json.dumps(body), {"Content-Type": "application/cloudevents+json"}
        )

    def check_problem(self, response: tuple[Any, Any, Any], status: int, code: str) -> None:
        self.assertEqual(response[:2], (status, "application/problem+json"))
        self.assertEqual(response[2].keys(), {"type", "title", "status", "detail"})
        self.assertEqual(response[2]["type"], f"urn:product:error:{code}")
        self.assertEqual(response[2]["status"], status)

    def test_approved_order_returns_the_order_with_the_decision(self) -> None:
        status, content_type, body = self.send(event(order()))
        self.assertEqual((status, content_type), (200, "application/json"))
        self.assertEqual(body, order(decision="approved", reason="within limit"))
        self.assertEqual(self.received, [order()])

    def test_rejected_order(self) -> None:
        self.result = Decision(approved=False, reason="zero amount")
        status, _, body = self.send(event(order(amount_cents=0)))
        self.assertEqual(status, 200)
        self.assertEqual(body, order(amount_cents=0, decision="rejected", reason="zero amount"))

    def test_decide_cannot_change_the_returned_order(self) -> None:
        def tamper(received: dict[str, Any]) -> Decision:
            received["contact"]["email"] = None
            received["amount_cents"] = 1
            return self.result

        with mock.patch.object(product_server, "decide", tamper):
            self.assertEqual(self.send(event(order()))[2], order(decision="approved", reason="within limit"))

    def test_order_outside_the_schema_answers_422_without_calling_decide(self) -> None:
        cases = {
            "body is not an object": [],
            "no data": without(event(order()), "data"),
            "null data": event(None),
            "missing field": event(without(order(), "origin_channel")),
            "empty order id": event(order(order_id="")),
            "numeric channel": event(order(origin_channel=1)),
            "negative amount": event(order(amount_cents=-1)),
            "text amount": event(order(amount_cents="100")),
            "boolean amount": event(order(amount_cents=True)),
            "fractional amount": event(order(amount_cents=1.5)),
            "null contact": event(order(contact=None)),
            "incomplete contact": event(order(contact={"email": None})),
            "numeric contact": event(order(contact={"email": None, "phone": 1})),
        }
        for name, body in cases.items():
            with self.subTest(name):
                self.check_problem(self.send(body), 422, "invalid-order")
        self.assertEqual(self.received, [])

    def test_malformed_body_answers_400(self) -> None:
        for body in (b"{", b"\xff", b""):
            with self.subTest(body=body):
                self.check_problem(request(self.port, "POST", "/v1/events", body), 400, "malformed")

    def test_body_above_the_limit_answers_413(self) -> None:
        response = request(self.port, "POST", "/v1/events", b" " * (product_server.MAX_BODY_BYTES + 1))
        self.check_problem(response, 413, "body-too-large")

    def test_invalid_content_length_answers_400(self) -> None:
        for length in ("abc", "-1"):
            with self.subTest(length=length):
                response = request(self.port, "POST", "/v1/events", None, {"Content-Length": length})
                self.check_problem(response, 400, "malformed")

    def test_failing_decision_answers_500_without_repeating_the_content(self) -> None:
        self.result = ValueError("person@example.com")
        response = self.send(event(order()))
        self.check_problem(response, 500, "decision-failed")
        self.assertNotIn("person@example.com", json.dumps([response, self.logs]))
        self.assertEqual(self.logs[0]["error_type"], "ValueError")
        self.assertEqual(self.logs[0]["event_id"], "event-1")

    def test_result_that_is_not_a_valid_decision_answers_500(self) -> None:
        results = (
            None,
            True,
            {"approved": True, "reason": "x"},
            Decision("yes", "x"),
            Decision(True, ""),
            Decision(True, None),
            Decision(True, "x" * 201),
        )
        for result in results:
            with self.subTest(result=result):
                self.result = result
                self.check_problem(self.send(event(order())), 500, "invalid-decision")

    def test_keeps_serving_after_a_failure(self) -> None:
        self.result = ValueError("x")
        self.send(event(order()))
        self.result = Decision(True, "x" * 200)
        self.assertEqual(self.send(event(order()))[0], 200)

    def test_health(self) -> None:
        status, content_type, body = request(self.port, "GET", "/health")
        self.assertEqual((status, content_type), (200, "application/json"))
        self.assertEqual(body, {"block": "product", "version": "2.0.0", "status": "ok", "ready": True})

    def test_unknown_route_answers_404(self) -> None:
        for method, path in (("GET", "/v1/events"), ("POST", "/health"), ("GET", "/")):
            with self.subTest(method=method, path=path):
                self.check_problem(request(self.port, method, path), 404, "not-found")


class TestProductProcess(unittest.TestCase):
    def start(self, port: Any) -> subprocess.Popen:
        process = subprocess.Popen(
            [sys.executable, "-m", "product"],
            cwd=SKELETON,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PRODUCT_PORT": str(port), "PRODUCT_HOST": "127.0.0.1"},
        )
        watchdog = threading.Timer(DEADLINE, process.kill)
        watchdog.start()
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.wait, DEADLINE)
        self.addCleanup(process.kill)
        self.addCleanup(watchdog.cancel)
        return process

    def test_announces_the_port_and_serves(self) -> None:
        announcement = json.loads(self.start(0).stderr.readline())
        self.assertEqual((announcement["block"], announcement["message"]), ("product", "listening"))
        self.assertEqual(request(announcement["port"], "GET", "/health")[0], 200)

    def test_busy_port_exits_with_code_3(self) -> None:
        with socket.create_server(("127.0.0.1", 0)) as busy:
            process = self.start(busy.getsockname()[1])
            self.assertEqual(json.loads(process.stderr.readline())["level"], "error")
            self.assertEqual(process.wait(DEADLINE), 3)

    def test_invalid_port_exits_with_code_2(self) -> None:
        for port in ("abc", "70000", ""):
            with self.subTest(port=port):
                process = self.start(port)
                self.assertIn("PRODUCT_PORT", json.loads(process.stderr.readline())["message"])
                self.assertEqual(process.wait(DEADLINE), 2)


if __name__ == "__main__":
    unittest.main()
