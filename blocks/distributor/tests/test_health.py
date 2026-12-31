"""Health probe semantics, HTTP error consistency, health contract and graceful shutdown."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import unittest
from pathlib import Path

from distributor.__main__ import serve_until_stopped
from distributor.adapters.inbound.health_server import HealthHttpServer
from distributor.application.worker import DistributorWorker
from distributor.config.loader import validate_config
from distributor.domain.errors import TransportError
from distributor.domain.resilience import ExponentialBackoff, ResilienceStateMachine

BLOCK_DIR = Path(__file__).resolve().parents[1]
CONTRACT_PATH = BLOCK_DIR / "contracts" / "health.openapi.json"
SOURCE = "analyses.decided"


def new_state() -> ResilienceStateMachine:
    return ResilienceStateMachine(ExponentialBackoff(1, 30))


class TestHealthStatus(unittest.TestCase):
    def test_worker_that_never_became_ready_is_unavailable(self) -> None:
        self.assertEqual(new_state().snapshot()["status"], "unavailable")

    def test_ready_worker_with_transport_is_ok(self) -> None:
        state = new_state()
        state.mark_ready()
        self.assertEqual(state.snapshot()["status"], "ok")

    def test_failing_transport_is_unavailable_until_it_recovers(self) -> None:
        state = new_state()
        state.mark_ready()
        state.set_transport_ok(False, SOURCE)
        snapshot = state.snapshot()
        self.assertEqual(snapshot["status"], "unavailable")
        self.assertEqual(snapshot["dependencies"]["transport"], "unavailable")
        state.set_transport_ok(True, SOURCE)
        self.assertEqual(state.snapshot()["status"], "ok")

    def test_pause_without_transport_failure_is_degraded(self) -> None:
        state = new_state()
        state.mark_ready()
        state.enter_pause(SOURCE)
        self.assertEqual(state.snapshot()["status"], "degraded")
        state.exit_pause(SOURCE)
        self.assertEqual(state.snapshot()["status"], "degraded", "single-read recovery is still degraded")
        state.on_topic_healthy(SOURCE)
        self.assertEqual(state.snapshot()["status"], "ok")


class HealthServerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.state = new_state()
        self.server = HealthHttpServer(("127.0.0.1", 0), self.state)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method: str, path: str = "/health") -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        try:
            conn.request(method, path)
            response = conn.getresponse()
            headers = {name.lower(): value for name, value in response.getheaders()}
            return response.status, headers, response.read()
        finally:
            conn.close()


class TestHealthHttp(HealthServerCase):
    def test_unavailable_answers_503_with_the_health_body(self) -> None:
        status, headers, raw = self.request("GET")
        self.assertEqual(status, 503)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(json.loads(raw)["status"], "unavailable")

    def test_ok_and_degraded_answer_200(self) -> None:
        self.state.mark_ready()
        self.assertEqual(self.request("GET")[0], 200)
        self.state.enter_pause(SOURCE)
        status, _, raw = self.request("GET", "/health?verbose=1")
        self.assertEqual((status, json.loads(raw)["status"]), (200, "degraded"))

    def test_other_methods_get_405_with_allow_and_a_problem_body(self) -> None:
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            with self.subTest(method=method):
                status, headers, raw = self.request(method)
                self.assertEqual(status, 405)
                self.assertEqual(headers["allow"], "GET")
                self.assertEqual(headers["content-type"], "application/problem+json")
                problem = json.loads(raw)
                self.assertEqual(problem["status"], 405)
                self.assertEqual(problem["type"], "urn:block:distributor:error:method-not-allowed")

    def test_head_gets_405_with_allow_and_no_body(self) -> None:
        status, headers, raw = self.request("HEAD")
        self.assertEqual((status, headers["allow"], raw), (405, "GET", b""))

    def test_unknown_route_is_a_404_problem(self) -> None:
        status, headers, raw = self.request("GET", "/healthz")
        self.assertEqual((status, headers["content-type"]), (404, "application/problem+json"))
        self.assertEqual(json.loads(raw)["type"], "urn:block:distributor:error:not-found")

    def test_errors_raised_by_the_http_library_are_problems_too(self) -> None:
        status, headers, raw = self.request("BREW")
        self.assertEqual((status, headers["content-type"]), (405, "application/problem+json"))
        self.assertEqual(headers["allow"], "GET")
        status, headers, raw = self.request("GET", "/" + "a" * 70000)
        self.assertEqual((status, headers["content-type"]), (414, "application/problem+json"))
        problem = json.loads(raw)
        self.assertEqual((problem["status"], problem["type"]), (414, "urn:block:distributor:error:http-414"))

    def test_unsupported_http_version_still_gets_a_status_line_and_headers(self) -> None:
        with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=5) as raw:
            raw.sendall(b"GET /health HTTP/9.9\r\n\r\n")
            answer = b""
            while chunk := raw.recv(4096):
                answer += chunk
        head, _, body = answer.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.0 505 "), head[:40])
        self.assertIn(b"application/problem+json", head.lower())
        self.assertEqual(json.loads(body)["status"], 505)


class TestHealthContract(HealthServerCase):
    """Drives the real server and requires every observed status and field to be declared."""

    def setUp(self) -> None:
        super().setUp()
        self.contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))

    def resolve(self, node: dict) -> dict:
        while "$ref" in node:
            target = self.contract
            for part in node["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            node = target
        return node

    def assert_declared(self, method: str, path: str, status: int, headers: dict[str, str], raw: bytes) -> None:
        route = path if path in self.contract["paths"] else "/{unknown}"
        operation = self.contract["paths"][route][method.lower()]
        self.assertIn(str(status), operation["responses"], f"{method} {path} -> {status} is not declared")
        response = self.resolve(operation["responses"][str(status)])
        for name in response.get("headers", {}):
            self.assertIn(name.lower(), headers)
        if not raw:
            return
        schema = self.resolve(response["content"][headers["content-type"]]["schema"])
        self.assert_matches(json.loads(raw), schema)

    def assert_matches(self, value: dict, schema: dict) -> None:
        self.assertEqual(set(schema["required"]) - set(value), set())
        self.assertFalse(schema["additionalProperties"])
        for name, item in value.items():
            self.assertIn(name, schema["properties"], f"field {name} is not declared")
            declared = self.resolve(schema["properties"][name])
            if "enum" in declared:
                self.assertIn(item, declared["enum"])
            if declared.get("type") == "object" and "properties" in declared:
                self.assert_matches(item, declared)

    def test_contract_is_declared_in_the_manifest(self) -> None:
        manifest = json.loads((BLOCK_DIR / "block.json").read_text(encoding="utf-8"))
        self.assertIn(
            {"name": "health", "type": "openapi", "path": "contracts/health.openapi.json"}, manifest["contracts"]
        )
        self.assertTrue(self.contract["openapi"].startswith("3.1."))
        self.assertIn(manifest["health_endpoint"], self.contract["paths"])

    def test_every_observed_response_is_declared(self) -> None:
        def unavailable() -> None:
            self.state.set_transport_ok(False, SOURCE)

        def degraded() -> None:
            self.state.set_transport_ok(True, SOURCE)
            self.state.enter_pause(SOURCE)

        seen = set()
        for prepare in (lambda: None, self.state.mark_ready, unavailable, degraded):
            prepare()
            for method, path in (("GET", "/health"), ("POST", "/health"), ("HEAD", "/health"), ("GET", "/other")):
                status, headers, raw = self.request(method, path)
                self.assert_declared(method, path, status, headers, raw)
                seen.add((method, path, status))
        self.assertLessEqual({("GET", "/health", 200), ("GET", "/health", 503)}, seen)

    def test_unsupported_http_version_answer_is_declared(self) -> None:
        with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=5) as raw:
            raw.sendall(b"GET /health HTTP/9.9\r\n\r\n")
            answer = b""
            while chunk := raw.recv(4096):
                answer += chunk
        head, _, body = answer.partition(b"\r\n\r\n")
        status = int(head.split()[1])
        self.assertEqual(status, 505)
        self.assert_declared("GET", "/health", status, {"content-type": "application/problem+json"}, body)
        self.assertIn("505", self.contract["paths"]["/{unknown}"]["get"]["responses"])

    def test_declared_health_statuses_are_the_ones_the_block_reports(self) -> None:
        status = self.contract["components"]["schemas"]["Health"]["properties"]["status"]
        self.assertEqual(sorted(status["enum"]), ["degraded", "ok", "unavailable"])


class DownTransport:
    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        raise TransportError("broker is down")


class SilentLogger:
    def log(self, level: str, message: str, event: dict | None = None, **fields: object) -> None:
        return


def worker_in_a_long_pause(state: ResilienceStateMachine) -> DistributorWorker:
    config = validate_config(
        {
            "subscription": "distributor",
            "source": {"topic": SOURCE},
            "targets": [
                {
                    "name": "copy",
                    "topic": "analyses.copy",
                    "event_type": "example.analysis.copied.v1",
                    "mapping": {"id": "$.id"},
                }
            ],
            "resilience": {"initial_pause_seconds": 30, "max_pause_seconds": 30},
        }
    )
    return DistributorWorker(config, DownTransport(), state, SilentLogger())


class TestGracefulShutdown(unittest.TestCase):
    def test_stop_interrupts_a_long_pause(self) -> None:
        worker = worker_in_a_long_pause(new_state())
        thread = threading.Thread(target=worker.run_forever, daemon=True)
        thread.start()
        time.sleep(0.2)
        started = time.monotonic()
        worker.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 2)

    def test_stop_request_ends_the_server_and_joins_the_worker(self) -> None:
        state = new_state()
        server = HealthHttpServer(("127.0.0.1", 0), state)
        port = server.server_address[1]
        stop = threading.Event()
        before = set(threading.enumerate())
        runner = threading.Thread(
            target=serve_until_stopped,
            args=(server, worker_in_a_long_pause(state), SilentLogger(), stop),
            daemon=True,
        )
        runner.start()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/health")
        self.assertEqual(conn.getresponse().status, 503)
        conn.close()

        stop.set()
        runner.join(5)
        self.assertFalse(runner.is_alive())
        leftovers = [t for t in set(threading.enumerate()) - before if t.is_alive()]
        self.assertEqual(leftovers, [], "worker and server threads must be joined")
        with self.assertRaises(OSError):
            http.client.HTTPConnection("127.0.0.1", port, timeout=2).request("GET", "/health")


if __name__ == "__main__":
    unittest.main()
