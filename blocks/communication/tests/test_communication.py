"""Unit and worker tests for communication building block."""

from __future__ import annotations

import unittest
from pathlib import Path

from communication.application.worker import CommunicationWorker
from communication.config.loader import ConfigurationError, load_config_and_templates, validate_config
from communication.domain.resilience import ExponentialBackoff, ResilienceStateMachine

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


class TestCommunicationDynamicChannelsAndFilters(unittest.TestCase):
    def test_custom_push_channel_and_template_filters(self) -> None:
        cfg, templates = load_config_and_templates(BLOCK_ROOT / "examples/minimal.config.json", {})
        event = {
            "specversion": "1.0",
            "id": "dec-9",
            "source": "urn:block:ingestion:product-example",
            "type": "example.analysis.decided.v1",
            "data": {
                "order_id": "ord-9",
                "amount_cents": 12550,
                "decision": "approved",
                "contact": {"email": "u@example.com", "device_id": "dev-abc"},
            },
        }
        tr = FakeTransport([{"receipt": "r1", "event": event}])
        state = ResilienceStateMachine(ExponentialBackoff(0.01, 0.1), {k: v.version for k, v in templates.items()})
        worker = CommunicationWorker(cfg, templates, tr, state, SilentLogger(), sleep_fn=lambda _: None)
        worker.poll_once()

        self.assertEqual(len(tr.published), 2)
        by_channel = {ev["data"]["channel"]: ev["data"] for _, ev in tr.published}
        self.assertEqual(by_channel["email"]["subject"], "Order ORD-9 approved")
        self.assertIn("125.50", by_channel["email"]["body"])
        self.assertEqual(by_channel["push"]["recipient"], "dev-abc")
        self.assertEqual(by_channel["push"]["metadata"], {"priority": "high"})
        self.assertEqual(tr.acked, ["r1"])

    def test_invalid_channel_reference_rejected(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config(
                {
                    "subscription": "c",
                    "source": {"topic": "a.in"},
                    "output": {"topic": "a.out", "event_type": "ex.msg.sent.v1"},
                    "templates_dir": "templates",
                    "channels": {"email": {"recipient_path": "$.email"}},
                    "rules": [{"template": "t", "channels": ["unknown_channel"]}],
                }
            )


if __name__ == "__main__":
    unittest.main()
