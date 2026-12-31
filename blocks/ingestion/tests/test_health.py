"""Health probe tests: status rules, HTTP error consistency, contract and graceful shutdown."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import unittest
from pathlib import Path

from ingestion.__main__ import run_until_stopped
from ingestion.adapters.inbound.health_server import HealthHttpServer
from ingestion.application.worker import IngestionWorker
from ingestion.config.loader import load_config
from ingestion.domain.errors import TransportError
from ingestion.domain.resilience import ExponentialBackoff, ResilienceStateMachine
from tests.schema_validator import is_valid

BLOCK_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = BLOCK_ROOT / "contracts/health.openapi.json"
PROBLEM_TYPE = "application/problem+json"


def new_state() -> ResilienceStateMachine:
    return ResilienceStateMachine(ExponentialBackoff(30.0, 60.0))


class RunningHealthServer:
    def __init__(self, state: ResilienceStateMachine) -> None:
        self.server = HealthHttpServer(("127.0.0.1", 0), state)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)

    def __enter__(self) -> "RunningHealthServer":
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(5)

    def request(self, method: str, path: str = "/health") -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path)
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            conn.close()

    def raw(self, request_bytes: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request_bytes)
            chunks = []
            while chunk := sock.recv(4096):
                chunks.append(chunk)
        return b"".join(chunks)


class TestHealthStatusRules(unittest.TestCase):
    def health(self, state: ResilienceStateMachine) -> tuple[int, dict]:
        with RunningHealthServer(state) as running:
            status, headers, body = running.request("GET")
        self.assertEqual(headers["content-type"], "application/json")
        return status, json.loads(body)

    def test_worker_that_never_became_ready_is_unavailable(self) -> None:
        status, body = self.health(new_state())
        self.assertEqual((status, body["status"], body["ready"]), (503, "unavailable", False))

    def test_ready_worker_is_ok(self) -> None:
        state = new_state()
        state.mark_ready()
        status, body = self.health(state)
        self.assertEqual((status, body["status"]), (200, "ok"))

    def test_required_dependency_down_is_unavailable(self) -> None:
        for dependency in ("transport", "destination"):
            with self.subTest(dependency=dependency):
                state = new_state()
                state.mark_ready()
                state.set_dependency(dependency, False)
                status, body = self.health(state)
                self.assertEqual((status, body["status"]), (503, "unavailable"))

    def test_required_dependency_recovers_to_ok(self) -> None:
        state = new_state()
        state.mark_ready()
        state.set_dependency("destination", False)
        state.set_dependency("destination", True)
        self.assertEqual(self.health(state)[1]["status"], "ok")

    def test_optional_idempotency_down_is_degraded(self) -> None:
        state = new_state()
        state.register_dependency("idempotency")
        state.mark_ready()
        state.set_dependency("idempotency", False)
        status, body = self.health(state)
        self.assertEqual((status, body["status"]), (200, "degraded"))

    def test_pause_with_dependencies_up_is_degraded(self) -> None:
        state = new_state()
        state.mark_ready()
        state.enter_pause("orders.channel-a")
        status, body = self.health(state)
        self.assertEqual((status, body["status"], body["phase"]), (200, "degraded", "paused"))


class TestHealthHttpErrors(unittest.TestCase):
    def assert_problem(self, body: bytes, status: int, slug: str) -> None:
        problem = json.loads(body)
        self.assertEqual(problem["status"], status)
        self.assertEqual(problem["type"], f"urn:block:ingestion:error:{slug}")
        self.assertEqual(set(problem), {"type", "title", "status", "detail"})

    def test_unsupported_methods_get_405_with_allow_and_problem_body(self) -> None:
        with RunningHealthServer(new_state()) as running:
            for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "BREW"):
                with self.subTest(method=method):
                    status, headers, body = running.request(method)
                    self.assertEqual((status, headers["allow"], headers["content-type"]), (405, "GET", PROBLEM_TYPE))
                    self.assert_problem(body, 405, "method-not-allowed")

    def test_head_gets_405_headers_without_body(self) -> None:
        with RunningHealthServer(new_state()) as running:
            status, headers, body = running.request("HEAD")
        self.assertEqual((status, headers["allow"], body), (405, "GET", b""))

    def test_unknown_route_is_a_404_problem(self) -> None:
        with RunningHealthServer(new_state()) as running:
            status, headers, body = running.request("GET", "/healthz")
        self.assertEqual((status, headers["content-type"]), (404, PROBLEM_TYPE))
        self.assert_problem(body, 404, "not-found")

    def test_malformed_request_is_a_problem_not_html(self) -> None:
        with RunningHealthServer(new_state()) as running:
            answer = running.raw(b"GET /health HTTP/9.9\r\n\r\n")
        head, _, body = answer.partition(b"\r\n\r\n")
        self.assertIn(PROBLEM_TYPE.encode(), head)
        self.assert_problem(body, int(head.split()[1]), f"http-{int(head.split()[1])}")


class TestHealthContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))

    def declared_schema(self, path: str, method: str, status: int, media_type: str) -> dict:
        response = self.contract["paths"][path][method]["responses"][str(status)]
        if "$ref" in response:
            response = self.contract["components"]["responses"][response["$ref"].rsplit("/", 1)[1]]
        return response["content"][media_type]["schema"]

    def test_block_declares_the_health_contract(self) -> None:
        block = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
        self.assertIn({"name": "health", "type": "openapi", "path": "contracts/health.openapi.json"}, block["contracts"])
        self.assertTrue(self.contract["openapi"].startswith("3.1."))

    def test_every_observed_health_answer_is_declared(self) -> None:
        ready, down = new_state(), new_state()
        ready.register_dependency("idempotency")
        ready.mark_ready()
        for state, expected in ((ready, 200), (down, 503)):
            with RunningHealthServer(state) as running:
                status, _, body = running.request("GET")
            self.assertEqual(status, expected)
            schema = self.declared_schema("/health", "get", status, "application/json")
            self.assertTrue(is_valid(json.loads(body), schema, self.contract), body)

    def test_every_observed_problem_is_declared(self) -> None:
        with RunningHealthServer(new_state()) as running:
            observed = [
                ("/health", "post", running.request("POST")),
                ("/{unknown}", "get", running.request("GET", "/other")),
                ("/{unknown}", "delete", running.request("DELETE", "/other")),
            ]
        for path, method, (status, _, body) in observed:
            with self.subTest(path=path, method=method):
                schema = self.declared_schema(path, method, status, PROBLEM_TYPE)
                self.assertTrue(is_valid(json.loads(body), schema, self.contract), body)


class UnreachableTransport:
    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        raise TransportError("broker unreachable")


class SilentLogger:
    def log(self, level: str, message: str, event=None, **fields) -> None:
        return


class TestGracefulShutdown(unittest.TestCase):
    def paused_worker(self, state: ResilienceStateMachine) -> IngestionWorker:
        config = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        return IngestionWorker(config, UnreachableTransport(), None, None, state, SilentLogger())

    def wait_for_pause(self, state: ResilienceStateMachine) -> None:
        deadline = time.monotonic() + 5
        while state.snapshot()["phase"] != "paused" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(state.snapshot()["phase"], "paused")

    def test_stop_interrupts_a_long_pause(self) -> None:
        state = new_state()
        worker = self.paused_worker(state)
        thread = threading.Thread(target=worker.run_forever, daemon=True)
        thread.start()
        self.wait_for_pause(state)
        started = time.monotonic()
        worker.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 2)

    def test_shutdown_request_stops_server_and_joins_worker(self) -> None:
        state = new_state()
        worker = self.paused_worker(state)
        server = HealthHttpServer(("127.0.0.1", 0), state)
        shutdown_requested = threading.Event()
        outcome: list[bool] = []
        runner = threading.Thread(
            target=lambda: outcome.append(run_until_stopped(server, worker, shutdown_requested)), daemon=True
        )
        runner.start()
        self.wait_for_pause(state)
        shutdown_requested.set()
        runner.join(5)
        self.assertEqual(outcome, [True])
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=1).close()


if __name__ == "__main__":
    unittest.main()
