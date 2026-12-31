"""Health endpoint (statuses, problem responses, OpenAPI contract) and graceful shutdown."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import unittest
from pathlib import Path

from communication.__main__ import serve_until_stopped
from communication.adapters.inbound.health_server import HealthHttpServer
from communication.domain.errors import TransportError
from communication.domain.resilience import ExponentialBackoff, ResilienceStateMachine
from tests.schema_validator import schema_errors
from tests.test_worker_resilience import RecordingLogger, WorkerHarness, message

BLOCK_ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((BLOCK_ROOT / "contracts/health.openapi.json").read_text(encoding="utf-8"))


def new_state() -> ResilienceStateMachine:
    return ResilienceStateMachine(ExponentialBackoff(1.0, 60.0), {"welcome": "1.0.0"})


class HealthServerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.state = new_state()
        self.server = HealthHttpServer(("127.0.0.1", 0), self.state)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def request(self, method: str, path: str = "/health") -> tuple[int, dict, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            conn.request(method, path)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def assert_declared(self, method: str, path: str, status: int, headers: dict, raw: bytes) -> None:
        responses = CONTRACT["paths"][path][method.lower()]["responses"]
        self.assertIn(str(status), responses, f"{method} {path} returned undeclared status {status}")
        declared = responses[str(status)]
        media_type = headers["Content-Type"]
        self.assertIn(media_type, declared["content"])
        for header in declared.get("headers", {}):
            self.assertIn(header, headers)
        errors = schema_errors(json.loads(raw), declared["content"][media_type]["schema"], CONTRACT)
        self.assertEqual(errors, [])


class TestHealthStatus(HealthServerCase):
    def test_worker_that_never_became_ready_is_unavailable(self) -> None:
        status, headers, raw = self.request("GET")
        self.assertEqual((status, json.loads(raw)["status"]), (503, "unavailable"))
        self.assert_declared("GET", "/health", status, headers, raw)

    def test_ready_worker_is_ok(self) -> None:
        self.state.mark_ready()
        status, headers, raw = self.request("GET")
        self.assertEqual((status, json.loads(raw)["status"]), (200, "ok"))
        self.assert_declared("GET", "/health", status, headers, raw)

    def test_transport_down_is_unavailable_even_when_ready(self) -> None:
        self.state.mark_ready()
        self.state.set_transport_ok(False)
        status, headers, raw = self.request("GET")
        body = json.loads(raw)
        self.assertEqual((status, body["status"]), (503, "unavailable"))
        self.assertEqual(body["dependencies"], {"transport": "unavailable"})
        self.assert_declared("GET", "/health", status, headers, raw)

    def test_recovering_worker_is_degraded_with_200(self) -> None:
        self.state.mark_ready()
        self.state.enter_pause(mark_single=True)
        self.state.exit_pause()
        status, headers, raw = self.request("GET")
        self.assertEqual((status, json.loads(raw)["status"]), (200, "degraded"))
        self.assert_declared("GET", "/health", status, headers, raw)

    def test_transport_recovers_to_ok(self) -> None:
        harness = WorkerHarness([TransportError("down"), [message("a")]])
        harness.worker.poll_once()
        self.assertEqual(harness.state.snapshot()["status"], "unavailable")
        harness.worker.poll_once()
        self.assertEqual(harness.state.snapshot()["status"], "ok")


class TestProblemResponses(HealthServerCase):
    def test_non_get_methods_get_405_with_allow(self) -> None:
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "BREW"):
            with self.subTest(method=method):
                status, headers, raw = self.request(method)
                self.assertEqual((status, headers["Allow"]), (405, "GET"))
                self.assertEqual(headers["Content-Type"], "application/problem+json")
                problem = json.loads(raw)
                self.assertEqual(problem["status"], 405)
                self.assertEqual(problem["type"], "urn:block:communication:error:method-not-allowed")
                self.assertEqual(schema_errors(problem, CONTRACT["components"]["schemas"]["Problem"], CONTRACT), [])

    def test_declared_non_get_operations_match_the_server(self) -> None:
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            with self.subTest(method=method):
                status, headers, raw = self.request(method)
                self.assert_declared(method, "/health", status, headers, raw)

    def test_head_gets_405_without_body(self) -> None:
        status, headers, raw = self.request("HEAD")
        self.assertEqual((status, headers["Allow"], raw), (405, "GET", b""))

    def test_unknown_route_is_a_problem(self) -> None:
        status, headers, raw = self.request("GET", "/nope")
        problem = json.loads(raw)
        self.assertEqual((status, headers["Content-Type"]), (404, "application/problem+json"))
        self.assertEqual(problem["type"], "urn:block:communication:error:not-found")
        self.assertEqual(schema_errors(problem, CONTRACT["components"]["schemas"]["Problem"], CONTRACT), [])

    def test_malformed_request_line_is_a_problem_not_html(self) -> None:
        with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=5) as sock:
            sock.sendall(b"GET /health HTTP/9.9.9\r\n\r\n")
            raw = b""
            while chunk := sock.recv(4096):
                raw += chunk
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertIn(b" 400 ", head.split(b"\r\n")[0])
        self.assertIn(b"application/problem+json", head)
        problem = json.loads(body)
        self.assertEqual((problem["status"], problem["type"]), (400, "urn:block:communication:error:bad-request"))


class TestContractShape(unittest.TestCase):
    def test_contract_is_oas_31_and_declared_in_the_manifest(self) -> None:
        manifest = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
        self.assertTrue(CONTRACT["openapi"].startswith("3.1."))
        self.assertIn(
            {"name": "health", "type": "openapi", "path": "contracts/health.openapi.json"}, manifest["contracts"]
        )

    def test_every_counter_and_phase_of_the_runtime_is_declared(self) -> None:
        snapshot = new_state().snapshot()
        schema = CONTRACT["components"]["schemas"]["Health"]
        self.assertEqual(set(schema["properties"]), set(snapshot))
        self.assertEqual(set(schema["properties"]["counters"]["properties"]), set(snapshot["counters"]))
        self.assertEqual(
            set(schema["properties"]["phase"]["enum"]), {"starting", "ready", "paused", "recovering_single"}
        )


class TestGracefulShutdown(unittest.TestCase):
    def test_stop_interrupts_a_long_pause(self) -> None:
        harness = WorkerHarness([])
        harness.transport.batches = [TransportError("down")] * 1000
        harness.worker = type(harness.worker)(
            harness.config, {}, harness.transport, ResilienceStateMachine(ExponentialBackoff(30.0, 60.0), {}), RecordingLogger()
        )
        thread = threading.Thread(target=harness.worker.run_forever, daemon=True)
        thread.start()
        time.sleep(0.1)
        started = time.monotonic()
        harness.worker.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 2.0)

    def test_stopped_worker_does_not_poll_again(self) -> None:
        harness = WorkerHarness([[message("a")]])
        harness.worker.stop()
        harness.worker.run_forever()
        self.assertEqual(harness.transport.read_sizes, [])

    def test_server_shutdown_stops_the_worker_thread(self) -> None:
        harness = WorkerHarness([], wait_seconds=0.0)
        worker = type(harness.worker)(harness.config, {}, harness.transport, harness.state, RecordingLogger())
        server = HealthHttpServer(("127.0.0.1", 0), harness.state)
        logger = RecordingLogger()
        result: list[int] = []
        runner = threading.Thread(target=lambda: result.append(serve_until_stopped(server, worker, logger)), daemon=True)
        before = threading.active_count()
        runner.start()
        deadline = time.monotonic() + 5
        while ("info", "listening") not in logger.records and time.monotonic() < deadline:
            time.sleep(0.01)
        server.shutdown()
        runner.join(5)
        self.assertEqual(result, [0])
        self.assertIn(("info", "stopped"), logger.records)
        self.assertLessEqual(threading.active_count(), before)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=0.5).close()


if __name__ == "__main__":
    unittest.main()
