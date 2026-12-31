"""AsyncAPI contract tests: the events the real worker reads and produces are the ones declared."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any, Iterator

from tests.schema_validator import schema_errors
from tests.test_worker_resilience import WorkerHarness, decided_event, message

BLOCK_ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((BLOCK_ROOT / "contracts/asyncapi.json").read_text(encoding="utf-8"))
DECLARED_EXTENSIONS = {"correlationid", "traceparent", "sourcetopic", "sourceid", "dedupverified"}


def resolve(pointer: str) -> Any:
    node: Any = CONTRACT
    for part in pointer.removeprefix("#/").split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def local_refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                yield value
            else:
                yield from local_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from local_refs(item)


def payload_of(message_name: str) -> dict[str, Any]:
    return resolve(CONTRACT["components"]["messages"][message_name]["payload"]["$ref"])


def produced_events(*events: dict[str, Any]) -> list[dict[str, Any]]:
    harness = WorkerHarness([[{"receipt": f"r-{event['id']}", "event": event} for event in events]])
    harness.worker.poll_once()
    return harness.transport.published


class TestContractShape(unittest.TestCase):
    def test_document_is_asyncapi_three_with_channels_operations_and_messages(self) -> None:
        self.assertRegex(CONTRACT["asyncapi"], r"^3\.")
        self.assertEqual(set(CONTRACT["channels"]), {"sourceTopic", "dispatchTopic"})
        self.assertEqual(set(CONTRACT["components"]["messages"]), {"domainEvent", "dispatchRequested"})

    def test_every_local_reference_resolves(self) -> None:
        refs = list(local_refs(CONTRACT))
        self.assertTrue(refs)
        for ref in refs:
            self.assertTrue(ref.startswith("#/"), ref)
            self.assertIsNotNone(resolve(ref), ref)

    def test_every_channel_declares_its_address_parameter_and_a_message_with_payload(self) -> None:
        for name, channel in CONTRACT["channels"].items():
            parameter = channel["address"].strip("{}")
            self.assertIn(parameter, channel["parameters"], name)
            for reference in channel["messages"].values():
                self.assertIn("payload", resolve(reference["$ref"]), name)

    def test_operations_receive_the_source_and_send_the_dispatch(self) -> None:
        actions = {
            operation["channel"]["$ref"].rsplit("/", 1)[-1]: operation["action"]
            for operation in CONTRACT["operations"].values()
        }
        self.assertEqual(actions, {"sourceTopic": "receive", "dispatchTopic": "send"})

    def test_dispatch_payload_is_a_closed_cloudevents_envelope_with_the_extensions(self) -> None:
        payload = payload_of("dispatchRequested")
        self.assertIs(payload["additionalProperties"], False)
        self.assertEqual(payload["properties"]["specversion"]["enum"], ["1.0"])
        self.assertLessEqual(DECLARED_EXTENSIONS, set(payload["properties"]))
        self.assertNotIn("dedupverified", payload["required"])
        self.assertIs(resolve(payload["properties"]["data"]["$ref"])["additionalProperties"], False)


class TestProducedEventsMatchTheContract(unittest.TestCase):
    def assert_declared(self, event: dict[str, Any], message_name: str) -> None:
        self.assertEqual(schema_errors(event, payload_of(message_name), CONTRACT), [])

    def test_each_dispatch_of_the_golden_path_validates(self) -> None:
        published = produced_events(decided_event("e1"))
        self.assertEqual([event["data"]["channel"] for event in published], ["email", "push"])
        for event in published:
            self.assert_declared(event, "dispatchRequested")

    def test_optional_attributes_copied_from_the_origin_are_declared(self) -> None:
        origin = decided_event("e2")
        origin.update(subject="ord-e2", dedupverified=True, correlationid="corr-1")
        published = produced_events(origin)
        self.assertTrue(published)
        for event in published:
            self.assertEqual((event["subject"], event["dedupverified"]), ("ord-e2", True))
            self.assert_declared(event, "dispatchRequested")

    def test_optional_attributes_of_the_wrong_type_are_not_forwarded(self) -> None:
        origin = decided_event("e7")
        origin.update(subject=["not", "text"], dedupverified="yes")
        published = produced_events(origin)
        self.assertTrue(published)
        for event in published:
            self.assertNotIn("subject", event)
            self.assertNotIn("dedupverified", event)
            self.assert_declared(event, "dispatchRequested")

    def test_channel_metadata_and_subject_fields_of_data_are_declared(self) -> None:
        by_channel = {event["data"]["channel"]: event["data"] for event in produced_events(decided_event("e3"))}
        self.assertIn("subject", by_channel["email"])
        self.assertEqual(by_channel["push"]["metadata"], {"priority": "high"})

    def test_contract_rejects_an_undeclared_attribute_or_data_field(self) -> None:
        event = produced_events(decided_event("e4"))[0]
        self.assertTrue(schema_errors({**event, "undeclared": 1}, payload_of("dispatchRequested"), CONTRACT))
        tampered = {**event, "data": {**event["data"], "provider": "x"}}
        self.assertTrue(schema_errors(tampered, payload_of("dispatchRequested"), CONTRACT))

    def test_consumed_event_validates_against_the_source_message(self) -> None:
        self.assert_declared(decided_event("e5"), "domainEvent")

    def test_event_the_worker_dead_letters_for_missing_attributes_is_not_a_valid_source_message(self) -> None:
        event = decided_event("e6")
        del event["source"]
        harness = WorkerHarness([[{"receipt": "r-e6", "event": event}]])
        harness.worker.poll_once()
        self.assertEqual(harness.transport.rejected, ["r-e6"])
        self.assertTrue(schema_errors(event, payload_of("domainEvent"), CONTRACT))


class TestExpiredReceiptThroughTheWorker(unittest.TestCase):
    def test_expired_receipt_on_ack_is_logged_not_counted_and_does_not_pause(self) -> None:
        harness = WorkerHarness([[message("late"), message("ok")]])
        harness.transport.ack = lambda topic, receipt: receipt != "r-late"
        harness.worker.poll_once()
        self.assertEqual(len(harness.transport.published), 4)
        self.assertEqual(harness.counters()["acked"], 1)
        self.assertIn(("warn", "expired receipt on ack"), harness.logger.records)
        self.assertEqual(harness.sleeps, [])
        self.assertEqual(harness.transport.rejected, [])


if __name__ == "__main__":
    unittest.main()
