"""Worker resilience tests: backoff accounting, recovery state and poison isolation."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path

from ingestion.application.worker import IngestionWorker
from ingestion.config.loader import load_config
from ingestion.domain.errors import DestinationRejectedError, DestinationUnavailableError, TransportError
from ingestion.domain.resilience import ExponentialBackoff, ResilienceStateMachine, WorkerPhase

BLOCK_ROOT = Path(__file__).resolve().parents[1]
TOPIC = "orders.channel-a"
FIXED_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
IDEMPOTENCY_CONFIG = {
    "url": "http://127.0.0.1:1",
    "lease_seconds": 60,
    "retention_seconds": 3600,
    "timeout_seconds": 2,
    "on_unavailable": "fail_closed",
    "key_path": None,
}


def raw_event(eid: str) -> dict:
    return {
        "specversion": "1.0",
        "id": eid,
        "source": "urn:system:channel-a",
        "type": "example.channel-a.order.received.v1",
        "data": {"order": {"id": f"ord-{eid}", "amount": "100"}, "customer": {"email": "a@example.com"}},
    }


def message(eid: str) -> dict:
    return {"receipt": f"r-{eid}", "deliveries": 1, "event": raw_event(eid)}


class RedeliveringTransport:
    """Transport fake that returns non-permanent nacks to the front of the queue and records lease extensions."""

    def __init__(self, messages: list[dict]) -> None:
        self.queue = list(messages)
        self.in_flight: dict[str, dict] = {}
        self.acked: list[str] = []
        self.dead: list[tuple[str, str]] = []
        self.nack_delays: list[float] = []
        self.nacked_receipts: list[list[str]] = []
        self.extensions: list[tuple[list[str], float]] = []
        self.extension_answers: list[list[str] | Exception] = []
        self.reads = 0
        self.published: list[dict] = []
        self.publish_failures = 0

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        return

    def read(self, topic: str, max_messages: int) -> list[dict]:
        self.reads += 1
        batch, self.queue = self.queue[:max_messages], self.queue[max_messages:]
        self.in_flight.update({m["receipt"]: m for m in batch})
        return batch

    def ack(self, topic: str, receipt: str) -> bool:
        self.in_flight.pop(receipt)
        self.acked.append(receipt)
        return True

    def nack(self, topic: str, receipts: list[str], reason: str, delay_seconds: float = 0.0, permanent: bool = False) -> None:
        returned = [self.in_flight.pop(r) for r in receipts]
        if permanent:
            self.dead.extend((m["receipt"], reason) for m in returned)
            return
        self.nack_delays.append(delay_seconds)
        self.nacked_receipts.append(list(receipts))
        self.queue = returned + self.queue

    def extend(self, topic: str, receipts: list[str], seconds: float) -> list[str]:
        """Extends every leased receipt, unless the test scripted an answer for this call."""
        self.extensions.append((list(receipts), seconds))
        if not self.extension_answers:
            return [r for r in receipts if r in self.in_flight]
        answer = self.extension_answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def publish(self, topic: str, event: dict) -> int | None:
        if self.publish_failures:
            self.publish_failures -= 1
            raise TransportError("publish failed")
        self.published.append(event)
        return 1


class ScriptedDestination:
    """Destination fake whose behaviour per order id is scripted by the test."""

    def __init__(self, failures: int = 0, healthy: bool = True) -> None:
        self.failures = failures
        self.healthy = healthy
        self.raise_for: dict[str, Exception] = {}
        self.calls: list[str] = []

    def deliver(self, event: dict) -> dict | None:
        order_id = event["data"]["order_id"]
        self.calls.append(order_id)
        if order_id in self.raise_for:
            raise self.raise_for[order_id]
        if self.failures:
            self.failures -= 1
            raise DestinationUnavailableError("down")
        return {"order_id": order_id, "decision": "approved"}

    def check_health(self) -> bool:
        return self.healthy


class SilentLogger:
    def log(self, level: str, message: str, event=None, **fields) -> None:
        return


class WorkerHarness:
    def __init__(self, messages: list[dict], destination: ScriptedDestination, idempotency=None) -> None:
        self.config = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        if idempotency is not None:
            self.config["idempotency"] = dict(IDEMPOTENCY_CONFIG)
        self.transport = RedeliveringTransport(messages)
        self.destination = destination
        self.state = ResilienceStateMachine(ExponentialBackoff(1.0, 60.0))
        self.sleeps: list[float] = []
        self.worker = IngestionWorker(
            self.config,
            self.transport,
            destination,
            idempotency,
            self.state,
            SilentLogger(),
            sleep_fn=self.sleeps.append,
            clock=lambda: FIXED_NOW,
        )
        self.worker.prepare()

    def poll(self, times: int = 1) -> None:
        for _ in range(times):
            self.worker.poll_once()

    def canonical_event(self, eid: str) -> dict:
        return self.worker._builder.build_canonical(raw_event(eid), 1, self.config["inputs"][0], FIXED_NOW, FIXED_NOW)

    @property
    def snapshot(self) -> dict:
        return self.state.snapshot()


class TestBackoffAccounting(unittest.TestCase):
    def test_each_failure_enters_pause_once_so_delays_double(self) -> None:
        """The failed message is held and retried in place: three pauses, no nack, one read."""
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=3))
        harness.poll()
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(harness.transport.reads, 1)

    def test_each_failure_returned_to_the_queue_enters_pause_once_so_delays_double(self) -> None:
        """When the lease extension fails every failure is one nack whose delay is the pause."""
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=3))
        harness.transport.extension_answers = [TransportError("extend failed") for _ in range(3)]
        harness.poll(3)
        self.assertEqual(harness.transport.nack_delays, [1.0, 2.0, 4.0])
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])

    def test_transport_read_failure_enters_pause_once(self) -> None:
        harness = WorkerHarness([], ScriptedDestination())

        def failing_read(topic: str, max_messages: int) -> list[dict]:
            raise TransportError("down")

        harness.transport.read = failing_read
        harness.poll(3)
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])
        self.assertEqual(harness.snapshot["dependencies"]["transport"], "unavailable")


class TestRecoveryStateIsCleared(unittest.TestCase):
    def _harness_in_single_read_recovery(self, messages: list[dict], destination: ScriptedDestination) -> WorkerHarness:
        harness = WorkerHarness(messages, destination)
        harness.transport.extension_answers = [TransportError("extend failed")]
        harness.poll()
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.RECOVERING_SINGLE.value)
        return harness

    def test_clean_empty_poll_returns_to_ready(self) -> None:
        harness = self._harness_in_single_read_recovery([message("1")], ScriptedDestination(failures=1))
        harness.transport.queue.clear()
        harness.poll()
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.READY.value)
        self.assertEqual(harness.snapshot["status"], "ok")
        self.assertEqual(harness.state.effective_batch_size(TOPIC, 10), 10)

    def test_permanent_rejection_returns_to_ready(self) -> None:
        destination = ScriptedDestination(failures=1)
        harness = self._harness_in_single_read_recovery([message("1")], destination)
        destination.raise_for["ord-1"] = DestinationRejectedError("rejected")
        harness.poll()
        self.assertEqual([receipt for receipt, _ in harness.transport.dead], ["r-1"])
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.READY.value)
        self.assertEqual(harness.snapshot["status"], "ok")


class TestPoisonIsolation(unittest.TestCase):
    def test_unexpected_exception_rejects_only_that_message(self) -> None:
        destination = ScriptedDestination()
        destination.raise_for["ord-2"] = RuntimeError("boom")
        harness = WorkerHarness([message("1"), message("2"), message("3")], destination)
        harness.poll()
        self.assertEqual(harness.transport.acked, ["r-1", "r-3"])
        self.assertEqual(harness.transport.dead, [("r-2", "unexpected RuntimeError")])
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(harness.sleeps, [])
        self.assertEqual(harness.snapshot["counters"]["dead_lettered"], 1)
        self.assertEqual(harness.snapshot["status"], "ok")

    def test_unexpected_exception_in_specification_rejects_only_that_message(self) -> None:
        harness = WorkerHarness([message("1"), message("2")], ScriptedDestination())
        harness.config["inputs"][0]["when"] = {"path": "$.order.id", "eq": "ord-2"}
        poisoned = harness.transport.queue[0]
        poisoned["event"] = None
        harness.poll()
        self.assertEqual([receipt for receipt, _ in harness.transport.dead], ["r-1"])
        self.assertEqual(harness.transport.acked, ["r-2"])


class TestOutputPublishFailure(unittest.TestCase):
    def test_redelivery_after_publish_failure_reuses_the_deterministic_output_id(self) -> None:
        """Delivery is at-least-once: the destination is called again, the output id is stable."""
        harness = WorkerHarness([message("1")], ScriptedDestination())
        harness.transport.publish_failures = 1
        harness.poll(2)
        self.assertEqual(harness.destination.calls, ["ord-1", "ord-1"])
        self.assertEqual(harness.transport.extensions, [])
        self.assertEqual(harness.transport.nack_delays, [1.0])
        self.assertEqual(harness.transport.acked, ["r-1"])
        self.assertEqual(len(harness.transport.published), 1)
        expected = harness.worker._builder.build_output(harness.canonical_event("1"), {}, "any.type", FIXED_NOW)
        self.assertEqual(harness.transport.published[0]["id"], expected["id"])


if __name__ == "__main__":
    unittest.main()
