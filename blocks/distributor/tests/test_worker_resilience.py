"""Regression tests for worker isolation, per-source failure state and pre-publish checks."""

from __future__ import annotations

import json
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from distributor.adapters.outbound.http_transport import HttpEventTransport
from distributor.application.worker import DistributorWorker
from distributor.config.loader import validate_config
from distributor.domain.errors import PermanentTransportError, ProjectionError, TransportError
from distributor.domain.projection import MAX_EVENT_BYTES, TRANSFORMS
from distributor.domain.resilience import ExponentialBackoff, ResilienceStateMachine

SOURCE_A = "analyses.decided"
SOURCE_B = "orders.created"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class ScriptedTransport:
    """In-memory transport whose failures are scripted per topic."""

    def __init__(self, queues: dict[str, list[dict]]) -> None:
        self.queues = {topic: list(msgs) for topic, msgs in queues.items()}
        self.read_failures: dict[str, int] = {}
        self.publish_errors: dict[str, Exception] = {}
        self.reads: list[tuple[str, int]] = []
        self.published: list[tuple[str, dict]] = []
        self.acked: list[str] = []
        self.rejected: list[str] = []
        self.delayed: list[tuple[list[str], float]] = []

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        return

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict]:
        self.reads.append((topic, max_messages))
        if self.read_failures.get(topic, 0) > 0:
            self.read_failures[topic] -= 1
            raise TransportError("broker unreachable")
        queue = self.queues.setdefault(topic, [])
        taken, self.queues[topic] = queue[:max_messages], queue[max_messages:]
        return taken

    def ack(self, topic: str, receipt: str) -> bool:
        self.acked.append(receipt)
        return True

    def nack(self, topic: str, receipts: list[str], reason: str, delay_seconds: float = 0.0, permanent: bool = False) -> int:
        if permanent:
            self.rejected.extend(receipts)
        else:
            self.delayed.append((list(receipts), delay_seconds))
        return len(receipts)

    def publish(self, topic: str, event: dict) -> int | None:
        if topic in self.publish_errors:
            raise self.publish_errors[topic]
        self.published.append((topic, event))
        return 1


class SilentLogger:
    def log(self, level: str, message: str, event=None, **fields) -> None:
        return


def message(receipt: str, amount=100, note: str = "ok") -> dict:
    return {
        "receipt": receipt,
        "event": {
            "specversion": "1.0",
            "id": f"evt-{receipt}",
            "source": "urn:block:ingestion:product-example",
            "type": "example.analysis.decided.v1",
            "data": {"order_id": f"ord-{receipt}", "amount": amount, "note": note},
        },
    }


def config(sources: list[str], amount_transforms: list[str] | None = None) -> dict:
    return validate_config(
        {
            "subscription": "dist-1",
            "sources": [{"topic": topic} for topic in sources],
            "resilience": {"initial_pause_seconds": 1, "max_pause_seconds": 60},
            "targets": [
                {
                    "name": "first",
                    "topic": "accounting.entries",
                    "event_type": "example.accounting.entry.v1",
                    "mapping": {
                        "order_id": "$.order_id",
                        "amount": {"$path": "$.amount", "$transforms": amount_transforms or []},
                    },
                },
                {
                    "name": "second",
                    "topic": "analytics.events",
                    "event_type": "example.analytics.recorded.v1",
                    "mapping": {"order_id": "$.order_id", "note": "$.note"},
                },
            ],
        }
    )


def build(cfg: dict, transport: ScriptedTransport, hex_gen=None):
    clock = FakeClock()
    state = ResilienceStateMachine(ExponentialBackoff(1, 60))
    kwargs = {"hex_gen": hex_gen} if hex_gen else {}
    worker = DistributorWorker(
        cfg, transport, state, SilentLogger(), sleep_fn=clock.sleep, monotonic=clock.monotonic, **kwargs
    )
    return worker, state, clock


class TestPoisonIsolation(unittest.TestCase):
    def test_overflowing_number_rejects_only_the_poison_message(self) -> None:
        batch = [message("r1"), message("r2"), message("r3", amount=10**400), message("r4"), message("r5")]
        transport = ScriptedTransport({SOURCE_A: batch})
        worker, state, clock = build(config([SOURCE_A], ["to_float"]), transport)

        worker.poll_once()

        self.assertEqual(transport.rejected, ["r3"])
        self.assertEqual(transport.acked, ["r1", "r2", "r4", "r5"])
        self.assertEqual(transport.delayed, [])
        self.assertEqual(clock.sleeps, [])
        counters = state.snapshot()["counters"]
        self.assertEqual((counters["dead_lettered"], counters["acked"]), (1, 4))

    def test_number_transforms_report_overflow_as_projection_error(self) -> None:
        with self.assertRaises(ProjectionError):
            TRANSFORMS["to_float"](10**400)
        with self.assertRaises(ProjectionError):
            TRANSFORMS["to_int"](float("inf"))

    def test_unexpected_exception_rejects_only_that_message(self) -> None:
        calls = {"count": 0}

        def flaky_hex(size: int) -> str:
            calls["count"] += 1
            if calls["count"] == 6:
                raise RuntimeError("entropy source broke")
            return "ab" * size

        transport = ScriptedTransport({SOURCE_A: [message("r1"), message("r2"), message("r3")]})
        worker, state, _ = build(config([SOURCE_A]), transport, hex_gen=flaky_hex)

        worker.poll_once()

        self.assertEqual(transport.rejected, ["r2"])
        self.assertEqual(transport.acked, ["r1", "r3"])
        self.assertEqual(state.snapshot()["status"], "ok")


class TestPrePublishChecks(unittest.TestCase):
    def test_oversized_second_projection_publishes_nothing(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("r1", note="x" * MAX_EVENT_BYTES)]})
        worker, state, _ = build(config([SOURCE_A]), transport)

        worker.poll_once()

        self.assertEqual(transport.published, [])
        self.assertEqual(transport.rejected, ["r1"])
        self.assertEqual(state.snapshot()["counters"]["dead_lettered"], 1)

    def test_size_is_measured_in_utf8_bytes(self) -> None:
        multibyte = "\u00e7" * (MAX_EVENT_BYTES // 2)
        transport = ScriptedTransport({SOURCE_A: [message("r1", note=multibyte)]})
        worker, _, _ = build(config([SOURCE_A]), transport)

        worker.poll_once()

        self.assertEqual(transport.published, [])
        self.assertEqual(transport.rejected, ["r1"])

    def test_unserializable_projection_publishes_nothing(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("r1", note="\ud800")]})
        worker, _, _ = build(config([SOURCE_A]), transport)

        worker.poll_once()

        self.assertEqual(transport.published, [])
        self.assertEqual(transport.rejected, ["r1"])

    def test_permanent_broker_rejection_dead_letters_without_pause(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("r1"), message("r2")]})
        transport.publish_errors["analytics.events"] = PermanentTransportError("content rejected")
        worker, state, clock = build(config([SOURCE_A]), transport)

        worker.poll_once()

        self.assertEqual(transport.rejected, ["r1", "r2"])
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(state.snapshot()["phase"], "ready")


class TestPerSourceFailureState(unittest.TestCase):
    def test_failing_source_does_not_starve_the_others(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [], SOURCE_B: [message("b1"), message("b2")]})
        transport.read_failures[SOURCE_A] = 100
        worker, state, clock = build(config([SOURCE_A, SOURCE_B]), transport)

        worker.poll_once()

        self.assertEqual(transport.acked, ["b1", "b2"])
        self.assertEqual(clock.sleeps, [])
        snapshot = state.snapshot()
        self.assertEqual(snapshot["status"], "unavailable")
        self.assertEqual(snapshot["dependencies"]["transport"], "unavailable")

    def test_healthy_source_does_not_hide_the_failing_one(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("a1")], SOURCE_B: []})
        transport.read_failures[SOURCE_B] = 100
        worker, state, _ = build(config([SOURCE_A, SOURCE_B]), transport)

        worker.poll_once()
        worker.poll_once()

        self.assertEqual(transport.acked, ["a1"])
        self.assertEqual(state.snapshot()["dependencies"]["transport"], "unavailable")

    def test_blocked_source_is_not_polled_before_its_backoff_expires(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [], SOURCE_B: []})
        transport.read_failures[SOURCE_A] = 100
        worker, _, _ = build(config([SOURCE_A, SOURCE_B]), transport)

        worker.poll_once()
        worker.poll_once()

        self.assertEqual([topic for topic, _ in transport.reads].count(SOURCE_A), 1)

    def test_one_backoff_step_per_failure(self) -> None:
        transport = ScriptedTransport({SOURCE_A: []})
        transport.read_failures[SOURCE_A] = 3
        worker, _, clock = build(config([SOURCE_A]), transport)

        for _ in range(8):
            worker.poll_once()

        self.assertEqual(clock.sleeps, [1.0, 2.0, 4.0])

    def test_publish_failure_defers_the_rest_of_the_batch_once(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("r1"), message("r2"), message("r3")]})
        transport.publish_errors["accounting.entries"] = TransportError("broker unreachable")
        worker, state, clock = build(config([SOURCE_A]), transport)

        worker.poll_once()
        worker.poll_once()

        self.assertEqual(transport.delayed, [(["r1", "r2", "r3"], 1.0)])
        self.assertEqual(clock.sleeps, [1.0])
        self.assertEqual(state.snapshot()["counters"]["nacked"], 3)


class TestRecoveryState(unittest.TestCase):
    def test_clean_empty_poll_clears_recovery_state(self) -> None:
        transport = ScriptedTransport({SOURCE_A: []})
        transport.read_failures[SOURCE_A] = 1
        worker, state, _ = build(config([SOURCE_A]), transport)

        worker.poll_once()
        self.assertEqual(state.snapshot()["phase"], "paused")
        worker.poll_once()
        worker.poll_once()

        snapshot = state.snapshot()
        self.assertEqual((snapshot["status"], snapshot["phase"]), ("ok", "ready"))
        worker.poll_once()
        self.assertEqual(transport.reads[-2:], [(SOURCE_A, 1), (SOURCE_A, 10)])

    def test_permanent_rejection_clears_recovery_state(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("r1", amount=10**400)]})
        transport.read_failures[SOURCE_A] = 1
        worker, state, _ = build(config([SOURCE_A], ["to_float"]), transport)

        worker.poll_once()
        worker.poll_once()
        worker.poll_once()

        self.assertEqual(transport.rejected, ["r1"])
        self.assertEqual(state.snapshot()["phase"], "ready")

    def test_backoff_restarts_after_recovery(self) -> None:
        transport = ScriptedTransport({SOURCE_A: []})
        worker, _, clock = build(config([SOURCE_A]), transport)

        for failures in (2, 1):
            transport.read_failures[SOURCE_A] = failures
            for _ in range(6):
                worker.poll_once()

        self.assertEqual(clock.sleeps, [1.0, 2.0, 1.0])


class TestIdlePacing(unittest.TestCase):
    """An empty poll always costs time: a long poll, or a bounded pause when the wait is zero."""

    @staticmethod
    def _zero_wait(sources: list[str]) -> dict:
        cfg = config(sources)
        cfg["polling"]["wait_seconds"] = 0
        return cfg

    def test_single_source_with_zero_wait_pauses_between_empty_reads(self) -> None:
        transport = ScriptedTransport({SOURCE_A: []})
        worker, _, clock = build(self._zero_wait([SOURCE_A]), transport)

        for _ in range(3):
            worker.poll_once()

        self.assertEqual(len(clock.sleeps), 3)
        for pause in clock.sleeps:
            self.assertGreater(pause, 0.0)
            self.assertLessEqual(pause, 1.0)

    def test_many_sources_with_zero_wait_pause_between_empty_reads(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [], SOURCE_B: []})
        worker, _, clock = build(self._zero_wait([SOURCE_A, SOURCE_B]), transport)

        worker.poll_once()

        self.assertEqual(len(clock.sleeps), 1)
        self.assertGreater(clock.sleeps[0], 0.0)
        self.assertLessEqual(clock.sleeps[0], 1.0)

    def test_single_source_with_a_long_poll_does_not_pause_again(self) -> None:
        transport = ScriptedTransport({SOURCE_A: []})
        worker, _, clock = build(config([SOURCE_A]), transport)

        worker.poll_once()

        self.assertEqual(clock.sleeps, [])

    def test_zero_wait_does_not_delay_a_source_with_work(self) -> None:
        transport = ScriptedTransport({SOURCE_A: [message("r1")]})
        worker, _, clock = build(self._zero_wait([SOURCE_A]), transport)

        worker.poll_once()

        self.assertEqual(transport.acked, ["r1"])
        self.assertEqual(clock.sleeps, [])


class _RejectingHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        status = int(re.search(r"topic-(\d+)", self.path).group(1))
        body = json.dumps({"status": status}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        return


class TestHttpTransportErrorMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _RejectingHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.transport = HttpEventTransport(f"http://127.0.0.1:{cls.server.server_address[1]}", "dist-1")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def test_broker_content_rejection_on_publish_is_permanent(self) -> None:
        for status in (400, 413):
            with self.subTest(status=status), self.assertRaises(PermanentTransportError):
                self.transport.publish(f"topic-{status}", {"id": "1"})

    def test_other_publish_failures_are_transient(self) -> None:
        for status in (404, 429, 500, 503):
            with self.subTest(status=status), self.assertRaises(TransportError):
                self.transport.publish(f"topic-{status}", {"id": "1"})

    def test_content_rejection_outside_publish_stays_transient(self) -> None:
        with self.assertRaises(TransportError):
            self.transport.read("topic-400", 1, 0)


if __name__ == "__main__":
    unittest.main()
