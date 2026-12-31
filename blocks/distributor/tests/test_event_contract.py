"""AsyncAPI contract: structure (AsyncAPI 3.0) and the events the block really produces."""

from __future__ import annotations

import json
import pathlib
import unittest
from datetime import datetime, timezone
from typing import Any

from distributor.config.loader import validate_config
from distributor.domain.projection import project_event

from tests.json_schema import is_valid

BLOCK = pathlib.Path(__file__).resolve().parents[1]
EVENT_SCHEMAS = BLOCK.parents[1] / "docs" / "en" / "events"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
SOURCE_TOPIC = "analyses.decided"


def contract() -> dict[str, Any]:
    return json.loads((BLOCK / "contracts" / "asyncapi.json").read_text(encoding="utf-8"))


def resolve(document: dict[str, Any], node: Any) -> Any:
    while isinstance(node, dict) and "$ref" in node:
        target: Any = document
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def local_refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        own = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
        return own + [ref for value in node.values() for ref in local_refs(value)]
    if isinstance(node, list):
        return [ref for value in node for ref in local_refs(value)]
    return []


def decided_event(**extra: Any) -> dict[str, Any]:
    event = {
        "specversion": "1.0",
        "id": "evt-1",
        "source": "urn:block:ingestion:product-example",
        "type": "example.analysis.decided.v1",
        "time": "2026-01-02T03:04:00Z",
        "data": {"order_id": "ord-1", "decision": "approved", "amount_cents": 1500, "origin_channel": "channel-a"},
    }
    event.update(extra)
    return event


def produced(origin: dict[str, Any]) -> list[dict[str, Any]]:
    config = validate_config(json.loads((BLOCK / "examples" / "minimal.config.json").read_text(encoding="utf-8")))
    return [derived for _, _, derived in project_event(SOURCE_TOPIC, origin, config, NOW)]


class TestAsyncApiStructure(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = contract()

    def test_declares_asyncapi_3_with_channels_operations_and_components(self) -> None:
        self.assertEqual(self.doc["asyncapi"], "3.0.0")
        for section in ("info", "channels", "operations", "components"):
            self.assertTrue(self.doc.get(section), section)

    def test_every_local_reference_resolves(self) -> None:
        for ref in local_refs(self.doc):
            self.assertTrue(ref.startswith("#/"), ref)
            self.assertIsNotNone(resolve(self.doc, {"$ref": ref}), ref)

    def test_every_templated_address_declares_its_parameters(self) -> None:
        for name, channel in self.doc["channels"].items():
            address = channel["address"]
            templated = {part.split("}")[0] for part in address.split("{")[1:]}
            self.assertEqual(templated, set(channel.get("parameters", {})), name)

    def test_every_channel_message_has_a_payload(self) -> None:
        for name, channel in self.doc["channels"].items():
            self.assertTrue(channel.get("messages"), name)
            for message in channel["messages"].values():
                self.assertIn("payload", resolve(self.doc, message), name)

    def test_block_receives_from_sources_and_sends_to_targets(self) -> None:
        actions = {}
        for operation in self.doc["operations"].values():
            channel = operation["channel"]["$ref"].rsplit("/", 1)[-1]
            actions[channel] = operation["action"]
            self.assertTrue(operation.get("messages"), channel)
        self.assertEqual(actions, {"sourceTopics": "receive", "targetTopics": "send"})

    def test_envelope_declares_the_cloudevents_attributes_and_extensions(self) -> None:
        envelope = resolve(self.doc, self.doc["components"]["messages"]["projectedEvent"]["payload"])
        self.assertFalse(envelope["additionalProperties"])
        self.assertEqual(
            set(envelope["required"]),
            {"specversion", "id", "source", "type", "time", "datacontenttype", "data",
             "correlationid", "traceparent", "sourcetopic", "sourceid"},
        )
        self.assertEqual(set(envelope["properties"]) - set(envelope["required"]), {"subject", "dedupverified"})


class TestProducedEvents(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = contract()
        self.envelope = self.doc["components"]["messages"]["projectedEvent"]["payload"]

    def assert_declared(self, event: dict[str, Any]) -> None:
        self.assertTrue(is_valid(event, self.envelope, self.doc), event)

    def test_events_from_the_shipped_example_match_the_contract(self) -> None:
        events = produced(decided_event())
        self.assertEqual([e["type"] for e in events],
                         ["example.accounting.entry.requested.v1", "example.analysis.recorded.v1"])
        for event in events:
            self.assert_declared(event)

    def test_optional_attributes_copied_from_the_origin_are_declared(self) -> None:
        origin = decided_event(subject="ord-1", dedupverified=True, correlationid="corr-1",
                               traceparent="00-" + "a" * 32 + "-" + "b" * 16 + "-01")
        for event in produced(origin):
            self.assertEqual((event["subject"], event["dedupverified"]), ("ord-1", True))
            self.assert_declared(event)

    def test_optional_attributes_of_the_wrong_type_are_not_copied(self) -> None:
        for event in produced(decided_event(subject=7, dedupverified="yes")):
            self.assertNotIn("subject", event)
            self.assertNotIn("dedupverified", event)
            self.assert_declared(event)

    def test_contract_rejects_an_undeclared_attribute(self) -> None:
        event = produced(decided_event())[0]
        self.assertFalse(is_valid({**event, "surprise": 1}, self.envelope, self.doc))
        self.assertFalse(is_valid({**event, "time": "yesterday"}, self.envelope, self.doc))
        self.assertFalse(is_valid({**event, "dedupverified": "yes"}, self.envelope, self.doc))
        self.assertFalse(is_valid({**event, "subject": 7}, self.envelope, self.doc))

    def test_received_message_accepts_the_decided_event_with_ingestion_extensions(self) -> None:
        received = self.doc["components"]["messages"]["sourceEvent"]["payload"]
        origin = decided_event(receivedat="2026-01-02T03:03:59Z", deliveries=2, dedupverified=False)
        self.assertTrue(is_valid(origin, received, self.doc))
        self.assertFalse(is_valid({**origin, "data": "text"}, received, self.doc))

    @unittest.skipUnless(EVENT_SCHEMAS.is_dir(), "event schemas are documented outside the block")
    def test_example_data_matches_the_documented_event_schemas(self) -> None:
        for origin in (decided_event(), decided_event(data={**decided_event()["data"], "reason": "limit"})):
            for event in produced(origin):
                schema = json.loads((EVENT_SCHEMAS / f"{event['type']}.schema.json").read_text(encoding="utf-8"))
                self.assertTrue(is_valid(event["data"], schema), event)


if __name__ == "__main__":
    unittest.main()
