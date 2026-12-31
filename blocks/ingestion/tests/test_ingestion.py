"""Unit and worker tests for ingestion block."""

from __future__ import annotations

import unittest
from pathlib import Path

from ingestion.application.worker import IngestionWorker
from ingestion.config.loader import ConfigurationError, load_config, validate_config
from ingestion.domain.errors import DestinationUnavailableError, MappingError
from ingestion.domain.mapper import apply_mapping
from ingestion.domain.resilience import ExponentialBackoff, ResilienceStateMachine, WorkerPhase
from ingestion.domain.specification import matches_specification
from ingestion.ports.outbound import LeaseState, LeaseTicket

BLOCK_ROOT = Path(__file__).resolve().parents[1]


class FakeTransport:
    def __init__(self, batches: dict[str, list[dict]]) -> None:
        self.batches = {k: list(v) for k, v in batches.items()}
        self.subscribed: list[tuple[str, int, float]] = []
        self.acked: list[tuple[str, str]] = []
        self.nacked: list[tuple[str, list[str], str, float, bool]] = []
        self.published: list[tuple[str, dict]] = []
        self.sub_count = 1
        self.extendable = True

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        self.subscribed.append((topic, max_deliveries, visibility_timeout_seconds))

    def read(self, topic: str, max_messages: int) -> list[dict]:
        items = self.batches.get(topic, [])
        take = items[:max_messages]
        self.batches[topic] = items[max_messages:]
        return take

    def ack(self, topic: str, receipt: str) -> bool:
        self.acked.append((topic, receipt))
        return True

    def nack(self, topic: str, receipts: list[str], reason: str, delay_seconds: float = 0.0, permanent: bool = False) -> None:
        self.nacked.append((topic, receipts, reason, delay_seconds, permanent))

    def extend(self, topic: str, receipts: list[str], seconds: float) -> list[str]:
        return list(receipts) if self.extendable else []

    def publish(self, topic: str, event: dict) -> int | None:
        self.published.append((topic, event))
        return self.sub_count


class FakeDestination:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.delivered: list[dict] = []

    def deliver(self, event: dict) -> dict | None:
        if self.fail:
            raise DestinationUnavailableError("down")
        self.delivered.append(event)
        return {**event["data"], "decision": "approved", "reason": "within limit"}

    def check_health(self) -> bool:
        return not self.fail


class FakeIdempotency:
    def __init__(self) -> None:
        self.seen: set[str] = set()
        self.reserved_keys: list[str] = []

    def reserve(self, key: str) -> LeaseTicket:
        self.reserved_keys.append(key)
        if key in self.seen:
            return LeaseTicket(LeaseState.COMPLETED)
        return LeaseTicket(LeaseState.CREATED, owner="tok-1")

    def complete(self, key: str, owner: str) -> None:
        self.seen.add(key)

    def release(self, key: str, owner: str) -> None:
        return

    def check_health(self) -> bool:
        return True


class SilentLogger:
    def log(self, level: str, message: str, event=None, **fields) -> None:
        return


def raw_event(eid: str = "e-1", amount: str = "12500", email: str = "  USER@Example.COM ") -> dict:
    return {
        "specversion": "1.0",
        "id": eid,
        "source": "urn:system:channel-a",
        "type": "example.channel-a.order.received.v1",
        "data": {"order": {"id": f"ord-{eid}", "amount": amount}, "customer": {"email": email}},
    }


class TestIngestionMapperAndSpec(unittest.TestCase):
    def test_mapper_transforms_coalesce_and_concat(self) -> None:
        mapping = {
            "order_id": {"$path": "$.order.id", "$transforms": ["trim", "upper"]},
            "amount": {"$path": "$.order.amount", "$transforms": ["to_int"]},
            "email": {"$coalesce": ["$.customer.primary", "$.customer.email"], "$transforms": ["trim", "lower"]},
            "tag": {"$concat": ["ch", "$.order.id"], "$separator": "-"},
            "masked": {"$path": "$.order.id", "$transforms": ["mask"]},
        }
        out = apply_mapping(mapping, raw_event("1", "4200"))
        self.assertEqual(out["order_id"], "ORD-1")
        self.assertEqual(out["amount"], 4200)
        self.assertEqual(out["email"], "user@example.com")
        self.assertEqual(out["tag"], "ch-ord-1")
        self.assertTrue(out["masked"].endswith("rd-1"))

    def test_missing_required_raises_mapping_error(self) -> None:
        with self.assertRaises(MappingError):
            apply_mapping({"x": "$.nonexistent"}, raw_event())

    def test_specification_evaluates_compound_rules(self) -> None:
        spec = {"all": [{"path": "$.order.id", "regex": "^ord-"}, {"path": "@.source", "eq": "urn:system:channel-a"}]}
        self.assertTrue(matches_specification(spec, raw_event("1")))

    def test_example_config_validates(self) -> None:
        cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        self.assertEqual(cfg["subscription"], "product-example")
        with self.assertRaises(ConfigurationError):
            validate_config({"subscription": "bad!"})


class TestIngestionWorker(unittest.TestCase):
    def test_end_to_end_with_custom_business_idempotency_key(self) -> None:
        cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        cfg["idempotency"] = {
            "url": "http://127.0.0.1:8120",
            "lease_seconds": 60,
            "retention_seconds": 3600,
            "timeout_seconds": 2,
            "on_unavailable": "fail_closed",
            "key_path": "$.order_id",
        }
        transport = FakeTransport(
            {
                "orders.channel-a": [
                    {"receipt": "r1", "deliveries": 1, "event": raw_event("1")},
                    {"receipt": "r2", "deliveries": 1, "event": raw_event("1")},
                ]
            }
        )
        dest = FakeDestination()
        idem = FakeIdempotency()
        state = ResilienceStateMachine(ExponentialBackoff(0.01, 0.1))
        worker = IngestionWorker(cfg, transport, dest, idem, state, SilentLogger(), sleep_fn=lambda _: None)

        worker.prepare()
        worker.poll_once()

        self.assertEqual(len(dest.delivered), 1)
        self.assertEqual(len(transport.published), 1)
        self.assertEqual(idem.reserved_keys, ["product-example:ord-1", "product-example:ord-1"])
        snap = state.snapshot()
        self.assertEqual(snap["counters"]["duplicates"], 1)
        self.assertEqual(snap["phase"], WorkerPhase.READY.value)

    def test_destination_failure_without_lease_extension_triggers_single_read_recovery(self) -> None:
        cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        transport = FakeTransport(
            {
                "orders.channel-a": [
                    {"receipt": "r1", "deliveries": 1, "event": raw_event("1")},
                    {"receipt": "r2", "deliveries": 1, "event": raw_event("2")},
                ]
            }
        )
        transport.extendable = False
        dest = FakeDestination(fail=True)
        state = ResilienceStateMachine(ExponentialBackoff(0.01, 0.1))

        def recover_during_sleep(_delay: float) -> None:
            dest.fail = False

        worker = IngestionWorker(cfg, transport, dest, None, state, SilentLogger(), sleep_fn=recover_during_sleep)
        worker.prepare()
        worker.poll_once()

        self.assertEqual(state.effective_batch_size("orders.channel-a", 10), 1)
        self.assertEqual(state.snapshot()["phase"], WorkerPhase.RECOVERING_SINGLE.value)
        self.assertEqual(len(transport.nacked), 1)
        # r1 was refused as expired: its lease returns it, so only the rest of the batch is nacked.
        self.assertEqual(transport.nacked[0][1], ["r2"])


if __name__ == "__main__":
    unittest.main()
