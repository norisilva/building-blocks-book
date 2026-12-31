"""Shape of the sample events and of the skeleton configs the reader starts from."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHALLENGE_ROOT / "acceptance"))

import expectation  # noqa: E402

CONFIG = CHALLENGE_ROOT / "skeleton" / "config"
TOPICS = ("orders.channel-a", "orders.channel-b", "orders.channel-c")
ENVELOPE = {"specversion", "id", "source", "type", "time", "datacontenttype", "data"}


def read_config(name: str) -> dict[str, Any]:
    return json.loads((CONFIG / f"{name}.json").read_text(encoding="utf-8-sig"))


def mapped_paths(mapping: Any) -> list[str]:
    if isinstance(mapping, str):
        return [mapping]
    if isinstance(mapping, dict):
        return [path for value in mapping.values() for path in mapped_paths(value)]
    return []


class TestSamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.samples = expectation.load_samples(CHALLENGE_ROOT / "samples")
        cls.orders = {
            topic: [expectation.read_order(topic, event) for event in events] for topic, events in cls.samples.items()
        }

    def test_there_is_one_sample_file_per_input_topic(self) -> None:
        self.assertEqual(tuple(self.samples), TOPICS)

    def test_every_sample_is_a_cloudevent_of_its_channel(self) -> None:
        for topic, events in self.samples.items():
            channel = topic.partition(".")[2]
            for event in events:
                with self.subTest(topic=topic, id=event["id"]):
                    self.assertEqual(event.keys(), ENVELOPE)
                    self.assertEqual(event["specversion"], "1.0")
                    self.assertEqual(event["type"], f"example.{channel}.order.received.v1")
                    self.assertEqual(event["source"], f"urn:system:{channel}")

    def test_the_three_source_formats_are_different(self) -> None:
        self.assertEqual(len({frozenset(events[0]["data"]) for events in self.samples.values()}), 3)

    def test_amounts_cover_each_rule_and_its_limit(self) -> None:
        minimum = {
            "orders.channel-a": {0, 100_000, 100_001},
            "orders.channel-b": {0, 50_001, 100_000, 100_001},
            "orders.channel-c": {0, 50_000, 50_001, 100_000, 100_001},
        }
        for topic, amounts in minimum.items():
            with self.subTest(topic=topic):
                self.assertLessEqual(amounts, {order.amount_cents for order in self.orders[topic] if order})

    def test_each_channel_has_email_only_phone_only_and_both(self) -> None:
        for topic, orders in self.orders.items():
            with self.subTest(topic=topic):
                shapes = {(bool(order.email), bool(order.phone)) for order in orders if order}
                self.assertEqual(shapes, {(True, False), (False, True), (True, True)})

    def test_a_single_event_lacks_a_required_field(self) -> None:
        poison = {
            topic: [event["id"] for event, order in zip(self.samples[topic], orders) if order is None]
            for topic, orders in self.orders.items()
        }
        self.assertEqual(poison, {"orders.channel-a": [], "orders.channel-b": ["b-0006"], "orders.channel-c": []})

    def test_a_single_event_is_repeated_and_identical(self) -> None:
        events = [event for topic in TOPICS for event in self.samples[topic]]
        repeated = [event for index, event in enumerate(events) if event in events[:index]]
        self.assertEqual([event["id"] for event in repeated], ["a-0001"])
        self.assertEqual(len({(event["source"], event["id"]) for event in events}), len(events) - 1)

    def test_every_order_has_its_own_id(self) -> None:
        ids = [order.order_id for topic in TOPICS for order in self.orders[topic] if order]
        self.assertEqual(len(set(ids)), len(ids) - 1)

    def test_no_sample_uses_the_hidden_boundary_ids(self) -> None:
        text = json.dumps(self.samples)
        self.assertNotIn("hidden-", text)


class TestSkeletonConfig(unittest.TestCase):
    def test_ingestion_reads_every_sample_topic(self) -> None:
        self.assertEqual(tuple(entry["topic"] for entry in read_config("ingestion")["inputs"]), TOPICS)

    def test_the_subject_is_the_order_id(self) -> None:
        for entry in read_config("ingestion")["inputs"]:
            with self.subTest(topic=entry["topic"]):
                self.assertEqual([entry["subject"]], mapped_paths(entry["mapping"]["order_id"]))

    def test_the_outputs_read_the_topic_ingestion_publishes(self) -> None:
        published = read_config("ingestion")["output"]["topic"]
        for name in ("distributor", "communication"):
            with self.subTest(block=name):
                self.assertEqual(read_config(name)["source"]["topic"], published)

    def test_no_target_receives_the_contact(self) -> None:
        for target in read_config("distributor")["targets"]:
            with self.subTest(target=target["name"]):
                self.assertFalse([path for path in mapped_paths(target["mapping"]) if "contact" in path])

    def test_only_accounting_depends_on_an_approved_decision(self) -> None:
        conditions = {target["name"]: target.get("when") for target in read_config("distributor")["targets"]}
        self.assertEqual(conditions, {"accounting": {"path": "$.decision", "eq": "approved"}, "analytics": None})

    def test_there_is_one_rule_per_decision_with_more_than_one_channel(self) -> None:
        config = read_config("communication")
        self.assertEqual({rule["when"]["eq"] for rule in config["rules"]}, {"approved", "rejected"})
        for rule in config["rules"]:
            with self.subTest(template=rule["template"]):
                self.assertGreater(len(rule["channels"]), 1)
                self.assertLessEqual(set(rule["channels"]), set(config["channels"]))
                folder = CONFIG / config["templates_dir"] / rule["template"]
                self.assertEqual({path.stem for path in folder.glob("*.txt")}, set(rule["channels"]))


if __name__ == "__main__":
    unittest.main()
