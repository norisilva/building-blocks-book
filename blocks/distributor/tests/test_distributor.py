"""Unit and worker tests for distributor building block."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path

from distributor.application.worker import DistributorWorker
from distributor.config.loader import ConfigurationError, load_config, validate_config
from distributor.domain.projection import project_event
from distributor.domain.resilience import ExponentialBackoff, ResilienceStateMachine

BLOCK_ROOT = Path(__file__).resolve().parents[1]


class FakeTransport:
    def __init__(self, msgs: list[dict]) -> None:
        self.msgs = list(msgs)
        self.published: list[tuple[str, dict]] = []
        self.acked: list[str] = []
        self.nacked: list[tuple[list[str], bool]] = []

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        return

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict]:
        take = self.msgs[:max_messages]
        self.msgs = self.msgs[max_messages:]
        return take

    def ack(self, topic: str, receipt: str) -> bool:
        self.acked.append(receipt)
        return True

    def nack(self, topic: str, receipts: list[str], reason: str, delay_seconds: float = 0.0, permanent: bool = False) -> int:
        self.nacked.append((receipts, permanent))
        return len(receipts)

    def publish(self, topic: str, event: dict) -> int | None:
        self.published.append((topic, event))
        return 1


class SilentLogger:
    def log(self, level: str, message: str, event=None, **fields) -> None:
        return


def decided_event(decision: str = "approved", amount: int = 12500, region: str = "br") -> dict:
    return {
        "specversion": "1.0",
        "id": "dec-1",
        "source": "urn:block:ingestion:product-example",
        "type": "example.analysis.decided.v1",
        "time": "2030-01-15T12:00:00Z",
        "data": {
            "order_id": "ord-1",
            "amount_cents": amount,
            "origin_channel": "channel-a",
            "decision": decision,
            "reason": "within limit",
            "region": region,
        },
    }


class TestDistributorProjectionAndWorker(unittest.TestCase):
    def test_compound_specification_and_dynamic_topic_routing(self) -> None:
        cfg = validate_config(
            {
                "subscription": "dist-1",
                "source": {"topic": "analyses.decided"},
                "targets": [
                    {
                        "name": "regional",
                        "topic_template": "analytics.{{$.region}}",
                        "allowed_topics": ["analytics.br", "analytics.us"],
                        "event_type": "example.analytics.recorded.v1",
                        "when": {"all": [{"path": "$.decision", "eq": "approved"}, {"path": "$.amount_cents", "gte": 1000}]},
                        "mapping": {
                            "order_id": {"$path": "$.order_id", "$transforms": ["upper"]},
                            "amount": "$.amount_cents",
                        },
                    }
                ],
            }
        )
        out = project_event("analyses.decided", decided_event(), cfg, datetime(2030, 1, 15, tzinfo=timezone.utc))
        self.assertEqual(len(out), 1)
        _, topic, derived = out[0]
        self.assertEqual(topic, "analytics.br")
        self.assertEqual(derived["data"]["order_id"], "ORD-1")

    def test_example_config_and_worker_flow(self) -> None:
        cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        tr = FakeTransport([{"receipt": "r1", "event": decided_event("approved")}])
        state = ResilienceStateMachine(ExponentialBackoff(0.01, 0.1))
        worker = DistributorWorker(cfg, tr, state, SilentLogger(), sleep_fn=lambda _: None)
        worker.poll_once()

        self.assertEqual([t for t, _ in tr.published], ["accounting.entries", "analytics.events"])
        self.assertEqual(tr.acked, ["r1"])
        self.assertTrue(state.snapshot()["ready"])

    def test_invalid_config_rejected(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config({"subscription": "dist", "targets": []})


if __name__ == "__main__":
    unittest.main()
