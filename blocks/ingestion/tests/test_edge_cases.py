"""Edge cases ported from the v1 ingestion suite (poison in batch, expired receipt, deep nesting)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from ingestion.application.worker import IngestionWorker
from ingestion.config.loader import load_config
from ingestion.domain.resilience import ExponentialBackoff, ResilienceStateMachine, WorkerPhase
from tests.test_ingestion import FakeDestination, FakeTransport, SilentLogger, raw_event

BLOCK_ROOT = Path(__file__).resolve().parents[1]
TOPIC = "orders.channel-a"


class SerializingDestination(FakeDestination):
    """Serializes the event as the HTTP adapter does before sending it."""

    def deliver(self, event: dict) -> dict | None:
        json.dumps(event)
        return super().deliver(event)


class ExpiringTransport(FakeTransport):
    def __init__(self, batches: dict[str, list[dict]], expired: set[str]) -> None:
        super().__init__(batches)
        self._expired = expired

    def ack(self, topic: str, receipt: str) -> bool:
        super().ack(topic, receipt)
        return receipt not in self._expired


def message(number: int, event: dict | None = None) -> dict:
    return {"receipt": f"r{number}", "deliveries": 1, "event": event or raw_event(str(number))}


def deeply_nested(levels: int) -> dict:
    root: dict = {}
    node = root
    for _ in range(levels):
        node["n"] = {}
        node = node["n"]
    return root


def build_worker(transport: FakeTransport, destination: FakeDestination, mapping_extra: dict | None = None):
    cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
    cfg["inputs"][0]["mapping"].update(mapping_extra or {})
    state = ResilienceStateMachine(ExponentialBackoff(0.01, 0.1))
    sleeps: list[float] = []
    worker = IngestionWorker(cfg, transport, destination, None, state, SilentLogger(), sleep_fn=sleeps.append)
    worker.prepare()
    return worker, state, sleeps


class TestPoisonInBatch(unittest.TestCase):
    def test_poison_in_the_middle_of_a_batch_of_five_rejects_only_itself(self) -> None:
        poison = raw_event("3")
        del poison["data"]["order"]["amount"]
        transport = FakeTransport({TOPIC: [message(1), message(2), message(3, poison), message(4), message(5)]})
        destination = FakeDestination()
        worker, state, sleeps = build_worker(transport, destination)

        worker.poll_once()

        self.assertEqual([receipt for _, receipt in transport.acked], ["r1", "r2", "r4", "r5"])
        self.assertEqual([(n[1], n[4]) for n in transport.nacked], [(["r3"], True)])
        self.assertEqual(len(transport.published), 4)
        counters = state.snapshot()["counters"]
        self.assertEqual((counters["dead_lettered"], counters["acked"]), (1, 4))
        self.assertEqual(sleeps, [])
        self.assertEqual(state.snapshot()["phase"], WorkerPhase.READY.value)

    def test_amount_that_is_not_a_number_is_a_permanent_rejection(self) -> None:
        transport = FakeTransport({TOPIC: [message(1, raw_event("1", amount="twelve")), message(2)]})
        worker, _, _ = build_worker(transport, FakeDestination())

        worker.poll_once()

        self.assertEqual([(n[1], n[4]) for n in transport.nacked], [(["r1"], True)])
        self.assertEqual([receipt for _, receipt in transport.acked], ["r2"])


class TestExpiredReceipt(unittest.TestCase):
    def test_expired_receipt_on_ack_is_not_counted_and_the_batch_continues(self) -> None:
        transport = ExpiringTransport({TOPIC: [message(1), message(2)]}, expired={"r1"})
        destination = FakeDestination()
        worker, state, sleeps = build_worker(transport, destination)

        worker.poll_once()

        self.assertEqual(len(destination.delivered), 2)
        self.assertEqual(state.snapshot()["counters"]["acked"], 1)
        self.assertEqual(transport.nacked, [])
        self.assertEqual(sleeps, [])

    def test_redelivery_after_an_expired_receipt_publishes_the_same_output_id(self) -> None:
        transport = ExpiringTransport({TOPIC: [message(1)]}, expired={"r1"})
        worker, _, _ = build_worker(transport, FakeDestination())
        worker.poll_once()
        transport.batches[TOPIC] = [{"receipt": "r1-again", "deliveries": 2, "event": raw_event("1")}]

        worker.poll_once()

        first, second = (event for _, event in transport.published)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual([receipt for _, receipt in transport.acked], ["r1", "r1-again"])


class TestDeepNesting(unittest.TestCase):
    def test_source_payload_too_deep_to_serialize_rejects_only_that_message(self) -> None:
        deep = raw_event("1")
        deep["data"]["blob"] = deeply_nested(100_000)
        shallow = raw_event("2")
        shallow["data"]["blob"] = {"n": {}}
        transport = FakeTransport({TOPIC: [message(1, deep), message(2, shallow)]})
        destination = SerializingDestination()
        worker, state, sleeps = build_worker(transport, destination, {"blob": "$.blob"})

        worker.poll_once()

        self.assertEqual([(n[1], n[2], n[4]) for n in transport.nacked], [(["r1"], "unexpected RecursionError", True)])
        self.assertEqual([receipt for _, receipt in transport.acked], ["r2"])
        self.assertEqual(sleeps, [])
        self.assertEqual(state.snapshot()["phase"], WorkerPhase.READY.value)


if __name__ == "__main__":
    unittest.main()
