"""Worker regression tests: poison isolation, pre-publish validation, recovery state and idle pacing."""

from __future__ import annotations

import unittest
from pathlib import Path

from communication.application.worker import CommunicationWorker
from communication.config.loader import load_config_and_templates
from communication.domain.errors import PermanentTransportError, TransportError
from communication.domain.resilience import ExponentialBackoff, ResilienceStateMachine

BLOCK_ROOT = Path(__file__).resolve().parents[1]


def decided_event(event_id: str, **data_overrides) -> dict:
    data = {
        "order_id": f"ord-{event_id}",
        "amount_cents": 12550,
        "decision": "approved",
        "contact": {"email": "u@example.com", "device_id": "dev-abc"},
    }
    data.update(data_overrides)
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": "urn:block:ingestion:product-example",
        "type": "example.analysis.decided.v1",
        "data": data,
    }


def message(event_id: str, **data_overrides) -> dict:
    return {"receipt": f"r-{event_id}", "event": decided_event(event_id, **data_overrides)}


class ScriptedTransport:
    """In-memory transport whose read and publish steps can be scripted to fail."""

    def __init__(self, batches: list) -> None:
        self.batches = list(batches)
        self.read_sizes: list[int] = []
        self.published: list[dict] = []
        self.acked: list[str] = []
        self.rejected: list[str] = []
        self.reasons: list[str] = []
        self.delayed: list[tuple[list[str], float]] = []
        self.publish_failures: dict[int, Exception] = {}
        self.publish_calls = 0

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        return

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict]:
        self.read_sizes.append(max_messages)
        if not self.batches:
            return []
        step = self.batches.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def ack(self, topic: str, receipt: str) -> bool:
        self.acked.append(receipt)
        return True

    def nack(self, topic: str, receipts: list[str], reason: str, delay_seconds: float = 0.0, permanent: bool = False) -> int:
        if permanent:
            self.rejected.extend(receipts)
            self.reasons.append(reason)
        else:
            self.delayed.append((list(receipts), delay_seconds))
        return len(receipts)

    def publish(self, topic: str, event: dict) -> int | None:
        self.publish_calls += 1
        failure = self.publish_failures.get(self.publish_calls)
        if failure is not None:
            raise failure
        self.published.append(event)
        return 1


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def log(self, level: str, message: str, event=None, **fields) -> None:
        self.records.append((level, message))


class WorkerHarness:
    def __init__(self, batches: list, max_messages: int = 10, wait_seconds: float | None = None) -> None:
        self.config, templates = load_config_and_templates(BLOCK_ROOT / "examples/minimal.config.json", {})
        self.config["polling"]["max_messages"] = max_messages
        if wait_seconds is not None:
            self.config["polling"]["wait_seconds"] = wait_seconds
        self.transport = ScriptedTransport(batches)
        self.state = ResilienceStateMachine(ExponentialBackoff(1.0, 60.0), {})
        self.sleeps: list[float] = []
        self.logger = RecordingLogger()
        self.worker = CommunicationWorker(
            self.config, templates, self.transport, self.state, self.logger, sleep_fn=self.sleeps.append
        )

    def counters(self) -> dict:
        return self.state.snapshot()["counters"]


class TestPoisonIsolation(unittest.TestCase):
    def test_unexpected_exception_rejects_only_the_poison_message(self) -> None:
        # 10**400 overflows float conversion inside the money filter: an unexpected, non-domain error.
        harness = WorkerHarness([[message("a"), message("poison", amount_cents=10**400), message("c")]])
        harness.worker.poll_once()
        self.assertEqual(harness.transport.acked, ["r-a", "r-c"])
        self.assertEqual(harness.transport.rejected, ["r-poison"])
        self.assertEqual(harness.transport.delayed, [])
        self.assertEqual(harness.sleeps, [])
        self.assertEqual(harness.counters()["dead_lettered"], 1)
        self.assertEqual(harness.state.snapshot()["status"], "ok")

    def test_five_poison_messages_in_one_batch_do_not_block_good_ones(self) -> None:
        batch = [message(f"p{i}", amount_cents=10**400) for i in range(5)]
        batch.insert(2, message("good"))
        harness = WorkerHarness([batch])
        harness.worker.poll_once()
        self.assertEqual(harness.transport.acked, ["r-good"])
        self.assertEqual(harness.transport.rejected, [f"r-p{i}" for i in range(5)])
        self.assertEqual(harness.counters()["dead_lettered"], 5)

    def test_event_that_is_not_an_object_is_rejected_alone(self) -> None:
        harness = WorkerHarness([[{"receipt": "r-bad", "event": ["not", "an", "object"]}, message("ok")]])
        harness.worker.poll_once()
        self.assertEqual(harness.transport.rejected, ["r-bad"])
        self.assertEqual(harness.transport.acked, ["r-ok"])


class TestValidationBeforeFirstPublish(unittest.TestCase):
    def test_oversized_dispatch_publishes_nothing(self) -> None:
        # email (first channel) is far above 256 KiB once rendered; push (second) would be small.
        harness = WorkerHarness([[message("big", order_id="x" * 300_000)]])
        harness.config["channels"]["push"].pop("max_length", None)
        harness.config["rules"][0]["channels"] = ["push", "email"]
        harness.worker.poll_once()
        self.assertEqual(harness.transport.published, [])
        self.assertEqual(harness.transport.rejected, ["r-big"])
        self.assertEqual(harness.counters()["dead_lettered"], 1)

    def test_size_limit_counts_utf8_bytes_not_characters(self) -> None:
        # 100000 three-byte characters: under the limit in characters, above it in bytes.
        harness = WorkerHarness([[message("mb", order_id="\u20ac" * 100_000)]])
        harness.worker.poll_once()
        self.assertEqual(harness.transport.published, [])
        self.assertEqual(harness.transport.rejected, ["r-mb"])

    def test_broker_content_rejection_is_permanent_and_does_not_pause(self) -> None:
        harness = WorkerHarness([[message("a"), message("b")]])
        harness.transport.publish_failures[1] = PermanentTransportError("message rejected by broker")
        harness.worker.poll_once()
        self.assertEqual(harness.transport.rejected, ["r-a"])
        self.assertEqual(harness.transport.acked, ["r-b"])
        self.assertEqual(harness.sleeps, [])


class TestRecoveryState(unittest.TestCase):
    def test_one_pause_per_failure_with_growing_delays(self) -> None:
        failures = [TransportError("down")] * 3
        harness = WorkerHarness(failures)
        for _ in failures:
            harness.worker.poll_once()
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])

    def test_transient_publish_failure_delays_the_rest_of_the_batch_once(self) -> None:
        harness = WorkerHarness([[message("a"), message("b"), message("c")]])
        harness.transport.publish_failures[3] = TransportError("down")
        harness.worker.poll_once()
        self.assertEqual(harness.transport.acked, ["r-a"])
        self.assertEqual(harness.transport.delayed, [(["r-b", "r-c"], 1.0)])
        self.assertEqual(harness.sleeps, [1.0])
        self.assertEqual(harness.state.snapshot()["phase"], "recovering_single")

    def test_clean_empty_poll_clears_recovery(self) -> None:
        harness = WorkerHarness([[message("a")], []])
        harness.transport.publish_failures[1] = TransportError("down")
        harness.worker.poll_once()
        harness.worker.poll_once()
        snapshot = harness.state.snapshot()
        self.assertEqual((snapshot["status"], snapshot["phase"]), ("ok", "ready"))
        harness.worker.poll_once()
        self.assertEqual(harness.transport.read_sizes, [10, 1, 10])

    def test_permanent_rejection_clears_recovery(self) -> None:
        harness = WorkerHarness([[message("a")], [message("poison", amount_cents=10**400)]])
        harness.transport.publish_failures[1] = TransportError("down")
        harness.worker.poll_once()
        harness.worker.poll_once()
        snapshot = harness.state.snapshot()
        self.assertEqual((snapshot["status"], snapshot["phase"]), ("ok", "ready"))

    def test_failed_read_forces_a_new_subscribe(self) -> None:
        harness = WorkerHarness([TransportError("subscription not found"), []])
        subscribes: list[str] = []
        harness.transport.subscribe = lambda topic, *_: subscribes.append(topic)
        harness.worker.poll_once()
        harness.worker.poll_once()
        self.assertEqual(len(subscribes), 2)


class TestIdlePacing(unittest.TestCase):
    def test_empty_poll_without_long_polling_does_not_spin(self) -> None:
        harness = WorkerHarness([], wait_seconds=0)
        harness.worker.poll_once()
        self.assertEqual(len(harness.sleeps), 1)
        self.assertGreater(harness.sleeps[0], 0)

    def test_empty_long_poll_does_not_add_sleep(self) -> None:
        harness = WorkerHarness([], wait_seconds=5)
        harness.worker.poll_once()
        self.assertEqual(harness.sleeps, [])


if __name__ == "__main__":
    unittest.main()
