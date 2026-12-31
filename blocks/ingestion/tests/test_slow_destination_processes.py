"""Real processes: a destination that is healthy but slow must not take a message to the dead-letter queue."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BLOCK_ROOT = Path(__file__).resolve().parents[1]
TRANSPORT_ROOT = BLOCK_ROOT.parents[1] / "tools" / "local-transport"
INPUT_TOPIC = "orders.channel-a"
OUTPUT_TOPIC = "analyses.decided"
SUBSCRIPTION = "product-example"
OBSERVER = "observer"
MAX_DELIVERIES = 3
SLOW_ATTEMPTS = MAX_DELIVERIES + 1
DESTINATION_TIMEOUT = 1.0
VISIBILITY = 2.0
SLOW_HEALTH_ATTEMPTS = 2
SLOW_HEALTH_TIMEOUT = 6.0
SLOW_HEALTH_VISIBILITY = 6.5
SLOW_HEALTH_DELAY = 5.5
SLOW_HEALTH_DRIP_INTERVAL = 1.0
SLOW_HEALTH_WAIT_SECONDS = 60
DRIP_INTERVAL = 0.25
DECISION = b'{"decision": "approved"}'
WAIT_SECONDS = 15
STOP_FLAGS = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
STOP_SIGNAL = getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM)


class SlowThenNormalDestination:
    """Answers GET /health after a delay; drips the first event answers one byte per interval, then answers normally."""

    def __init__(self, slow_attempts: int, health_delay: float = 0.0, drip_interval: float = DRIP_INTERVAL) -> None:
        self.attempts: list[dict[str, Any]] = []
        self.health_probes = 0
        self._closing = threading.Event()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                stub.health_probes += 1
                if stub._closing.wait(health_delay):
                    return
                self._send_head(b"{}")
                self.wfile.write(b"{}")

            def do_POST(self) -> None:
                stub.attempts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self._send_head(DECISION)
                if len(stub.attempts) > slow_attempts:
                    self.wfile.write(DECISION)
                else:
                    self._drip(DECISION)

            def _send_head(self, body: bytes) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()

            def _drip(self, body: bytes) -> None:
                try:
                    for index in range(len(body)):
                        self.wfile.write(body[index : index + 1])
                        self.wfile.flush()
                        if stub._closing.wait(drip_interval):
                            return
                except OSError:
                    return

            def log_message(self, *args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._closing.set()
        self._server.shutdown()
        self._server.server_close()


class BlockProcess:
    """A module started with ``python -m`` on a free port; the port comes from its first log line."""

    def __init__(self, module: str, cwd: Path, env: dict[str, str], *args: str) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-m", module, *args], cwd=cwd, env={**os.environ, **env},
            stderr=subprocess.PIPE, text=True, encoding="utf-8", creationflags=STOP_FLAGS,
        )
        self.log_lines: list[str] = []
        first_line = self._process.stderr.readline()
        self._drain = threading.Thread(target=self._keep_reading, daemon=True)
        self._drain.start()
        try:
            self.base = f"http://127.0.0.1:{json.loads(first_line)['port']}"
        except (ValueError, KeyError):
            self.stop()
            raise AssertionError(f"{module} did not start: {first_line!r}") from None

    def _keep_reading(self) -> None:
        for line in self._process.stderr:
            self.log_lines.append(line)

    def stop(self) -> None:
        if self._process.poll() is None:
            self._process.send_signal(STOP_SIGNAL)
            try:
                self._process.wait(WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(WAIT_SECONDS)
        self._drain.join(WAIT_SECONDS)
        self._process.stderr.close()


def call(method: str, url: str, body: Any = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=WAIT_SECONDS) as response:
            return _unpack(response)
    except urllib.error.HTTPError as error:
        with error:
            return _unpack(error)


def _unpack(response: Any) -> tuple[int, Any]:
    raw = response.read()
    return response.status, (json.loads(raw) if raw else None)


def ingestion_config(transport_url: str, destination_url: str, timeout: float, visibility: float) -> dict[str, Any]:
    return {
        "subscription": SUBSCRIPTION,
        "transport": {
            "url": transport_url, "max_deliveries": MAX_DELIVERIES, "visibility_timeout_seconds": visibility,
        },
        "polling": {"max_messages": 1, "wait_seconds": 0.1},
        "resilience": {"initial_pause_seconds": 0.2, "max_pause_seconds": 0.5},
        "inputs": [
            {
                "topic": INPUT_TOPIC,
                "event_type": "example.analysis.requested.v1",
                "mapping": {"order_id": {"$path": "$.order.id"}},
            }
        ],
        "destination": {"url": f"{destination_url}/v1/events", "timeout_seconds": timeout},
        "output": {"topic": OUTPUT_TOPIC, "event_type": "example.analysis.decided.v1"},
    }


def source_event() -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": "evt-slow-1",
        "source": "urn:system:channel-a",
        "type": "example.order.received.v1",
        "time": "2030-01-15T12:00:00Z",
        "datacontenttype": "application/json",
        "data": {"order": {"id": "order-1"}},
    }


class TestSlowDestinationWithRealProcesses(unittest.TestCase):
    wait_seconds = WAIT_SECONDS

    def start(self, destination: SlowThenNormalDestination, timeout: float, visibility: float) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.destination = destination
        self.addCleanup(self.destination.close)
        self.transport = BlockProcess(
            "local_transport", TRANSPORT_ROOT, {"TRANSPORT_PORT": "0", "TRANSPORT_DATA": folder.name}
        )
        self.addCleanup(self.transport.stop)
        self.topics = f"{self.transport.base}/v1/topics"
        observer = f"{self.topics}/{OUTPUT_TOPIC}/subscriptions/{OBSERVER}"
        self.assertEqual(call("PUT", observer, {})[0], 201)
        config_path = Path(folder.name) / "ingestion.json"
        config = ingestion_config(self.transport.base, self.destination.base, timeout, visibility)
        config_path.write_text(json.dumps(config), "utf-8")
        self.ingestion = BlockProcess("ingestion", BLOCK_ROOT, {"INGESTION_PORT": "0"}, "--config", str(config_path))
        self.addCleanup(self.ingestion.stop)

    def _wait_for(self, description: str, condition) -> Any:
        deadline = time.monotonic() + self.wait_seconds
        while time.monotonic() < deadline:
            found = condition()
            if found:
                return found
            time.sleep(0.05)
        self.fail(f"timed out waiting for {description}; ingestion log: {self.ingestion.log_lines}")

    def _health(self) -> dict[str, Any]:
        return call("GET", f"{self.ingestion.base}/health")[1]

    def _decided_events(self) -> list[dict[str, Any]]:
        reads = f"{self.topics}/{OUTPUT_TOPIC}/subscriptions/{OBSERVER}/reads"
        return call("POST", reads, {"max": 10, "wait_seconds": 0})[1]["messages"]

    def assert_decided_on_the_first_delivery(self, slow_attempts: int) -> None:
        self._wait_for("ingestion to subscribe", lambda: self._health()["ready"])
        self.assertEqual(call("POST", f"{self.topics}/{INPUT_TOPIC}/messages", source_event())[0], 202)

        decided = self._wait_for("the decided event", self._decided_events)
        counters = self._wait_for("the ack", lambda: self._health()["counters"]["acked"] and self._health())["counters"]

        attempts = self.destination.attempts
        self.assertEqual(len(attempts), slow_attempts + 1)
        self.assertGreater(self.destination.health_probes, 0)
        self.assertEqual([attempt["deliveries"] for attempt in attempts], [1] * len(attempts))
        self.assertEqual(len(decided), 1)
        self.assertEqual(decided[0]["event"]["data"], {"decision": "approved"})
        expected = {"read": 1, "delivered": 1, "published": 1, "acked": 1, "nacked": 0, "dead_lettered": 0}
        self.assertEqual({name: counters[name] for name in expected}, expected)
        subscription = f"{self.topics}/{INPUT_TOPIC}/subscriptions/{SUBSCRIPTION}"
        self.assertEqual(call("GET", f"{subscription}/dlq")[1], {"dead_letters": []})
        self.assertEqual(call("POST", f"{subscription}/reads", {"max": 10, "wait_seconds": 0})[1], {"messages": []})

    def test_message_survives_more_slow_attempts_than_max_deliveries_and_is_decided_after_recovery(self) -> None:
        self.start(SlowThenNormalDestination(SLOW_ATTEMPTS), DESTINATION_TIMEOUT, VISIBILITY)
        self.assertGreater(SLOW_ATTEMPTS, MAX_DELIVERIES - 1)
        self.assert_decided_on_the_first_delivery(SLOW_ATTEMPTS)

    def test_slow_health_answer_does_not_take_the_lease_of_the_retry(self) -> None:
        """The probe and the call together outlast the visibility timeout; the retries must not spend a delivery."""
        self.wait_seconds = SLOW_HEALTH_WAIT_SECONDS
        self.assertGreater(SLOW_HEALTH_DELAY + SLOW_HEALTH_TIMEOUT, SLOW_HEALTH_VISIBILITY)
        destination = SlowThenNormalDestination(SLOW_HEALTH_ATTEMPTS, SLOW_HEALTH_DELAY, SLOW_HEALTH_DRIP_INTERVAL)
        self.start(destination, SLOW_HEALTH_TIMEOUT, SLOW_HEALTH_VISIBILITY)
        self.assert_decided_on_the_first_delivery(SLOW_HEALTH_ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
