"""Contract tests: what the block really produces must be declared in contracts/."""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ingestion.adapters.outbound.http_adapters import HttpDestinationClient
from ingestion.application.worker import IngestionWorker
from ingestion.config.loader import load_config
from ingestion.domain.errors import (
    DestinationRejectedError,
    DestinationUnavailableError,
    IdempotencyUnavailableError,
    MappingError,
)
from ingestion.domain.resilience import ExponentialBackoff, ResilienceStateMachine
from tests.schema_validator import is_valid
from tests.test_ingestion import FakeDestination, FakeTransport, SilentLogger, raw_event

BLOCK_ROOT = Path(__file__).resolve().parents[1]
INPUT_TOPIC = "orders.channel-a"


def load_contract(name: str) -> dict[str, Any]:
    return json.loads((BLOCK_ROOT / "contracts" / name).read_text(encoding="utf-8"))


def resolve(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        target: Any = root
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def local_refs(node: Any) -> list[str]:
    if isinstance(node, dict):
        own = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
        return own + [ref for value in node.values() for ref in local_refs(value)]
    if isinstance(node, list):
        return [ref for item in node for ref in local_refs(item)]
    return []


def channel_payload(doc: dict[str, Any], channel: str) -> dict[str, Any]:
    messages = doc["channels"][channel]["messages"]
    (message,) = messages.values()
    return resolve(resolve(message, doc)["payload"], doc)


class UnavailableIdempotency:
    def reserve(self, key: str):
        raise IdempotencyUnavailableError("down")

    def check_health(self) -> bool:
        return False


def run_worker(event: dict[str, Any], idempotency=None) -> tuple[FakeTransport, FakeDestination]:
    cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
    if idempotency is not None:
        cfg["idempotency"] = {
            "url": "http://127.0.0.1:1",
            "lease_seconds": 60,
            "retention_seconds": 3600,
            "timeout_seconds": 2,
            "on_unavailable": "fail_open",
            "key_path": None,
        }
    transport = FakeTransport({INPUT_TOPIC: [{"receipt": "r1", "deliveries": 2, "event": event}]})
    destination = FakeDestination()
    state = ResilienceStateMachine(ExponentialBackoff(0.01, 0.1))
    worker = IngestionWorker(cfg, transport, destination, idempotency, state, SilentLogger(), sleep_fn=lambda _: None)
    worker.prepare()
    worker.poll_once()
    return transport, destination


class TestSubjectUsesTheTransformedValue(unittest.TestCase):
    def test_subject_takes_the_value_of_the_mapping_field_with_the_same_path(self) -> None:
        event = raw_event("1")
        event["data"]["order"]["id"] = "  ord-1  "
        transport, destination = run_worker(event)
        self.assertEqual(destination.delivered[0]["data"]["order_id"], "ord-1")
        self.assertEqual(destination.delivered[0]["subject"], "ord-1")
        self.assertEqual(transport.published[0][1]["subject"], "ord-1")

    def test_subject_without_a_mapping_field_keeps_the_source_value(self) -> None:
        cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        inp = dict(cfg["inputs"][0], subject="$.customer.email")
        event = raw_event("1", email="a@example.com")
        del inp["mapping"]["contact"]
        from datetime import datetime, timezone

        from ingestion.domain.cloudevents import CloudEventBuilder

        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        canonical = CloudEventBuilder("product-example").build_canonical(event, 1, inp, now, now)
        self.assertEqual(canonical["subject"], "a@example.com")

    def test_numeric_transformed_subject_becomes_text_and_blank_is_rejected(self) -> None:
        from datetime import datetime, timezone

        from ingestion.domain.cloudevents import CloudEventBuilder

        cfg = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        builder = CloudEventBuilder("product-example")
        by_amount = dict(cfg["inputs"][0], subject="$.order.amount")
        self.assertEqual(builder.build_canonical(raw_event("1", "4200"), 1, by_amount, now, now)["subject"], "4200")
        blank = raw_event("1")
        blank["data"]["order"]["id"] = "   "
        with self.assertRaises(MappingError):
            builder.build_canonical(blank, 1, cfg["inputs"][0], now, now)


class TestAsyncApiContract(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = load_contract("asyncapi.json")

    def test_document_is_asyncapi_3_with_operations_and_resolvable_refs(self) -> None:
        self.assertTrue(self.doc["asyncapi"].startswith("3."))
        self.assertTrue(self.doc["operations"])
        for ref in local_refs(self.doc):
            self.assertIs(type(resolve({"$ref": ref}, self.doc)), dict, ref)
        actions = {operation["action"] for operation in self.doc["operations"].values()}
        self.assertEqual(actions, {"receive", "send"})

    def test_every_channel_declares_its_address_parameters_and_a_payload(self) -> None:
        for name, channel in self.doc["channels"].items():
            placeholders = set(_placeholders(channel["address"]))
            self.assertTrue(placeholders, name)
            self.assertEqual(placeholders, set(channel["parameters"]), name)
            self.assertEqual(channel_payload(self.doc, name)["type"], "object", name)

    def test_produced_output_event_is_declared_field_by_field(self) -> None:
        payload = channel_payload(self.doc, "outputTopic")
        self.assertIs(payload["additionalProperties"], False)
        transport, _ = run_worker(raw_event("1"))
        event = transport.published[0][1]
        self.assertTrue(is_valid(event, payload, self.doc), event)
        self.assertLessEqual(set(event), set(payload["properties"]))
        for extension in ("correlationid", "traceparent", "sourcetopic", "sourceid"):
            self.assertIn(extension, payload["required"])

    def test_output_event_without_verified_deduplication_is_declared(self) -> None:
        payload = channel_payload(self.doc, "outputTopic")
        transport, _ = run_worker(raw_event("1"), UnavailableIdempotency())
        event = transport.published[0][1]
        self.assertIs(event["dedupverified"], False)
        self.assertTrue(is_valid(event, payload, self.doc), event)

    def test_output_schema_rejects_an_undeclared_attribute(self) -> None:
        payload = channel_payload(self.doc, "outputTopic")
        transport, _ = run_worker(raw_event("1"))
        self.assertFalse(is_valid({**transport.published[0][1], "surprise": 1}, payload, self.doc))

    def test_source_event_accepted_by_the_block_matches_the_input_payload(self) -> None:
        payload = channel_payload(self.doc, "inputTopics")
        self.assertTrue(is_valid(raw_event("1"), payload, self.doc))
        self.assertFalse(is_valid({"id": "1", "source": "s", "type": "t", "data": []}, payload, self.doc))


def _placeholders(address: str) -> list[str]:
    return [part.split("}")[0] for part in address.split("{")[1:]]


class StubDestination:
    """Product stand-in that records the request and answers a scripted status."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.answer: tuple[int, bytes] = (200, b'{"decision": "approved"}')
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                stub.requests.append({"method": "POST", "path": self.path, "headers": dict(self.headers), "body": body})
                self._answer()

            def do_GET(self) -> None:
                stub.requests.append({"method": "GET", "path": self.path})
                self._answer()

            def _answer(self) -> None:
                status, body = stub.answer
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class TestDestinationContract(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = load_contract("destination.openapi.json")
        self.stub = StubDestination()
        self.addCleanup(self.stub.close)
        self.client = HttpDestinationClient(
            f"{self.stub.base}/v1/events", f"{self.stub.base}/health", 2.0, {"X-Product-Token": "abc"}
        )
        _, destination = run_worker(raw_event("1"))
        self.canonical = destination.delivered[0]
        self.post = self.doc["paths"]["/v1/events"]["post"]

    def test_document_is_openapi_3_1_with_resolvable_refs(self) -> None:
        self.assertTrue(self.doc["openapi"].startswith("3.1."))
        for ref in local_refs(self.doc):
            self.assertIs(type(resolve({"$ref": ref}, self.doc)), dict, ref)

    def test_request_sent_to_the_product_is_declared(self) -> None:
        self.client.deliver(self.canonical)
        request = self.stub.requests[0]
        self.assertEqual((request["method"], request["path"]), ("POST", "/v1/events"))
        content = resolve(self.post["requestBody"], self.doc)["content"]
        media_type = request["headers"]["Content-Type"].split(";")[0]
        self.assertIn(media_type, content)
        schema = resolve(content[media_type]["schema"], self.doc)
        self.assertIs(schema["additionalProperties"], False)
        sent = json.loads(request["body"])
        self.assertTrue(is_valid(sent, schema, self.doc), sent)
        for extension in ("correlationid", "traceparent", "sourcetopic", "sourceid", "receivedat", "deliveries"):
            self.assertIn(extension, schema["required"])

    def test_canonical_event_without_verified_deduplication_is_declared(self) -> None:
        _, destination = run_worker(raw_event("1"), UnavailableIdempotency())
        content = resolve(self.post["requestBody"], self.doc)["content"]
        schema = resolve(content["application/cloudevents+json"]["schema"], self.doc)
        self.assertIs(destination.delivered[0]["dedupverified"], False)
        self.assertTrue(is_valid(destination.delivered[0], schema, self.doc))

    def test_every_answer_the_block_distinguishes_is_declared(self) -> None:
        responses = self.post["responses"]
        self.stub.answer = (200, b'{"decision": "approved"}')
        self.assertEqual(self.client.deliver(self.canonical), {"decision": "approved"})
        ok_schema = resolve(resolve(responses["200"], self.doc)["content"]["application/json"]["schema"], self.doc)
        self.assertTrue(is_valid({"decision": "approved"}, ok_schema, self.doc))
        self.assertFalse(is_valid(["not", "an", "object"], ok_schema, self.doc))

        self.stub.answer = (204, b"")
        self.assertIsNone(self.client.deliver(self.canonical))
        self.assertNotIn("content", resolve(responses["204"], self.doc))

        self.stub.answer = (422, b'{"type": "about:blank", "title": "rejected", "status": 422}')
        with self.assertRaises(DestinationRejectedError):
            self.client.deliver(self.canonical)
        self.assertIn("application/problem+json", resolve(responses["422"], self.doc)["content"])

        for status in (200, 500, 503, 404):
            self.stub.answer = (status, b"[]")
            with self.assertRaises(DestinationUnavailableError):
                self.client.deliver(self.canonical)
        self.assertIn("default", responses)

    def test_health_probe_answers_are_declared(self) -> None:
        responses = self.doc["paths"]["/health"]["get"]["responses"]
        self.stub.answer = (200, b"{}")
        self.assertTrue(self.client.check_health())
        self.stub.answer = (503, b"{}")
        self.assertFalse(self.client.check_health())
        self.assertEqual(self.stub.requests[-1]["path"], "/health")
        self.assertIn("200", responses)
        self.assertIn("default", responses)

    def test_problem_schema_follows_rfc_9457(self) -> None:
        problem = self.doc["components"]["schemas"]["Problem"]
        self.assertLessEqual({"type", "title", "status", "detail", "instance"}, set(problem["properties"]))


if __name__ == "__main__":
    unittest.main()
