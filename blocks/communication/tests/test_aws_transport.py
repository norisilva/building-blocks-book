"""AWS SQS/SNS adapter tests driven by fake clients: no boto3 and no network involved."""

from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

from communication.adapters.outbound.aws_sqs_transport import MAX_MESSAGE_BYTES, AwsSqsSnsTransport
from communication.application.worker import CommunicationWorker
from communication.config.loader import ConfigurationError, load_config_and_templates, validate_config
from communication.domain.errors import (
    PermanentTransportError,
    TransportConfigurationError,
    TransportError,
)
from communication.domain.resilience import ExponentialBackoff, ResilienceStateMachine

BLOCK_ROOT = Path(__file__).resolve().parents[1]
ADAPTER_FILE = BLOCK_ROOT / "communication" / "adapters" / "outbound" / "aws_sqs_transport.py"
SOURCE = "analyses.decided"
OUTPUT = "communications.dispatches"
QUEUE_URL = "https://sqs.example/queue"
DLQ_URL = "https://sqs.example/queue-dlq"
TOPIC_ARN = "arn:aws:sns:us-east-1:000000000000:dispatches"


class FakeClientError(Exception):
    """Shaped like botocore.exceptions.ClientError."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": code}}


class FakeSqs:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.calls: list[tuple[str, dict]] = []
        self.failures: dict[str, Exception] = {}

    def _record(self, name: str, kwargs: dict) -> None:
        self.calls.append((name, kwargs))
        if name in self.failures:
            raise self.failures[name]

    def named(self, name: str) -> list[dict]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def get_queue_attributes(self, **kwargs) -> dict:
        self._record("get_queue_attributes", kwargs)
        return {"Attributes": {"QueueArn": "arn:aws:sqs:us-east-1:000000000000:queue"}}

    def receive_message(self, **kwargs) -> dict:
        self._record("receive_message", kwargs)
        return {"Messages": self.messages}

    def delete_message(self, **kwargs) -> dict:
        self._record("delete_message", kwargs)
        return {}

    def change_message_visibility(self, **kwargs) -> dict:
        self._record("change_message_visibility", kwargs)
        return {}

    def send_message(self, **kwargs) -> dict:
        self._record("send_message", kwargs)
        return {}


class FakeSns:
    def __init__(self) -> None:
        self.published: list[dict] = []
        self.failure: Exception | None = None

    def publish(self, **kwargs) -> dict:
        if self.failure:
            raise self.failure
        self.published.append(kwargs)
        return {"MessageId": "m-1"}


def sqs_message(receipt: str, body: str, deliveries: int = 1) -> dict:
    return {"ReceiptHandle": receipt, "Body": body, "Attributes": {"ApproximateReceiveCount": str(deliveries)}}


def build() -> tuple[AwsSqsSnsTransport, FakeSqs, FakeSns]:
    sqs, sns = FakeSqs(), FakeSns()
    transport = AwsSqsSnsTransport(
        queue_urls={SOURCE: QUEUE_URL},
        dlq_urls={SOURCE: DLQ_URL},
        topic_arns={OUTPUT: TOPIC_ARN},
        sqs_client=sqs,
        sns_client=sns,
    )
    return transport, sqs, sns


class TestRead(unittest.TestCase):
    def test_long_polling_rounds_up_and_caps_at_twenty(self) -> None:
        transport, sqs, _ = build()
        for wait in (0.4, 5, 99):
            transport.read(SOURCE, 5, wait)
        self.assertEqual([c["WaitTimeSeconds"] for c in sqs.named("receive_message")], [1, 5, 20])

    def test_zero_wait_stays_zero(self) -> None:
        transport, sqs, _ = build()
        transport.read(SOURCE, 5, 0)
        self.assertEqual(sqs.named("receive_message")[0]["WaitTimeSeconds"], 0)

    def test_batch_size_is_clamped_to_one_to_ten(self) -> None:
        transport, sqs, _ = build()
        for size in (0, 7, 100):
            transport.read(SOURCE, size, 1)
        self.assertEqual([c["MaxNumberOfMessages"] for c in sqs.named("receive_message")], [1, 7, 10])

    def test_sns_envelope_is_unwrapped_and_deliveries_reported(self) -> None:
        transport, sqs, _ = build()
        envelope = {"Type": "Notification", "TopicArn": "arn:x", "Message": json.dumps({"id": "e1"})}
        sqs.messages = [sqs_message("r1", json.dumps(envelope), deliveries=3)]
        self.assertEqual(transport.read(SOURCE, 10, 1), [{"receipt": "r1", "deliveries": 3, "event": {"id": "e1"}}])

    def test_invalid_bodies_do_not_break_the_batch(self) -> None:
        transport, sqs, _ = build()
        sqs.messages = [
            sqs_message("r1", "{not json"),
            sqs_message("r2", json.dumps([1, 2])),
            sqs_message("r3", json.dumps({"TopicArn": "arn:x", "Message": "{broken"})),
            sqs_message("r4", json.dumps({"id": "good"})),
        ]
        batch = transport.read(SOURCE, 10, 1)
        self.assertEqual([m["receipt"] for m in batch], ["r1", "r2", "r3", "r4"])
        self.assertEqual([m["event"] for m in batch], [None, None, None, {"id": "good"}])

    def test_unknown_topic_is_a_configuration_error(self) -> None:
        transport, _, _ = build()
        with self.assertRaises(TransportConfigurationError):
            transport.read("other.topic", 1, 1)
        with self.assertRaises(TransportConfigurationError):
            transport.subscribe("other.topic", 5, 30)

    def test_error_classification(self) -> None:
        cases = {
            "ThrottlingException": TransportError,
            "InternalError": TransportError,
            "AccessDenied": TransportConfigurationError,
            "AWS.SimpleQueueService.NonExistentQueue": TransportConfigurationError,
        }
        for code, expected in cases.items():
            transport, sqs, _ = build()
            sqs.failures["receive_message"] = FakeClientError(code)
            with self.assertRaises(TransportError) as ctx:
                transport.read(SOURCE, 1, 1)
            self.assertIs(type(ctx.exception), expected, code)

    def test_network_failure_is_transient(self) -> None:
        transport, sqs, _ = build()
        sqs.failures["receive_message"] = ConnectionError("down")
        with self.assertRaises(TransportError) as ctx:
            transport.read(SOURCE, 1, 1)
        self.assertIs(type(ctx.exception), TransportError)


class TestAck(unittest.TestCase):
    def test_ack_deletes_the_message(self) -> None:
        transport, sqs, _ = build()
        self.assertTrue(transport.ack(SOURCE, "r1"))
        self.assertEqual(sqs.named("delete_message"), [{"QueueUrl": QUEUE_URL, "ReceiptHandle": "r1"}])

    def test_expired_receipt_returns_false(self) -> None:
        for code in ("ReceiptHandleIsInvalid", "InvalidParameterValue"):
            transport, sqs, _ = build()
            sqs.failures["delete_message"] = FakeClientError(code)
            self.assertFalse(transport.ack(SOURCE, "r1"), code)


class TestNack(unittest.TestCase):
    def test_permanent_nack_copies_body_to_dlq_then_deletes(self) -> None:
        transport, sqs, _ = build()
        body = json.dumps({"id": "e1", "data": {"name": "Jo\u00e3o"}}, ensure_ascii=False)
        sqs.messages = [sqs_message("r1", body)]
        transport.read(SOURCE, 10, 1)
        self.assertEqual(transport.nack(SOURCE, ["r1"], "bad template", permanent=True), 1)
        sent = sqs.named("send_message")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["QueueUrl"], DLQ_URL)
        self.assertEqual(sent[0]["MessageBody"], body)
        self.assertEqual(
            sent[0]["MessageAttributes"]["rejectionreason"], {"DataType": "String", "StringValue": "bad template"}
        )
        self.assertEqual(sqs.named("delete_message"), [{"QueueUrl": QUEUE_URL, "ReceiptHandle": "r1"}])
        self.assertEqual(sqs.named("change_message_visibility"), [])
        names = [name for name, _ in sqs.calls]
        self.assertLess(names.index("send_message"), names.index("delete_message"))

    def test_permanent_nack_never_requeues_with_zero_visibility(self) -> None:
        transport, sqs, _ = build()
        self.assertEqual(transport.nack(SOURCE, ["never-read"], "x", permanent=True), 0)
        self.assertEqual(sqs.named("change_message_visibility"), [])
        self.assertEqual(sqs.named("delete_message"), [])

    def test_failed_dlq_send_keeps_the_message_in_the_queue(self) -> None:
        transport, sqs, _ = build()
        sqs.messages = [sqs_message("r1", "{}")]
        transport.read(SOURCE, 10, 1)
        sqs.failures["send_message"] = FakeClientError("ServiceUnavailable")
        with self.assertRaises(TransportError):
            transport.nack(SOURCE, ["r1"], "x", permanent=True)
        self.assertEqual(sqs.named("delete_message"), [])

    def test_delayed_nack_rounds_up_and_caps_visibility(self) -> None:
        transport, sqs, _ = build()
        self.assertEqual(transport.nack(SOURCE, ["r1"], "x", delay_seconds=1.2), 1)
        self.assertEqual(transport.nack(SOURCE, ["r2"], "x", delay_seconds=999999), 1)
        self.assertEqual([c["VisibilityTimeout"] for c in sqs.named("change_message_visibility")], [2, 43200])

    def test_delayed_nack_skips_expired_receipts(self) -> None:
        transport, sqs, _ = build()
        sqs.failures["change_message_visibility"] = FakeClientError("ReceiptHandleIsInvalid")
        self.assertEqual(transport.nack(SOURCE, ["r1", "r2"], "x", delay_seconds=1), 0)
        self.assertEqual(len(sqs.named("change_message_visibility")), 2)


class TestPublish(unittest.TestCase):
    def test_publish_keeps_utf8_and_reports_unknown_subscriber_count(self) -> None:
        transport, _, sns = build()
        self.assertIsNone(transport.publish(OUTPUT, {"id": "e1", "data": {"name": "Jo\u00e3o"}}))
        self.assertEqual(sns.published[0]["TopicArn"], TOPIC_ARN)
        self.assertIn("Jo\u00e3o", sns.published[0]["Message"])

    def test_size_limit_is_checked_in_utf8_bytes_before_calling_sns(self) -> None:
        transport, _, sns = build()
        overhead = len(json.dumps({"d": ""}))
        fits = {"d": "\u00e3" * ((MAX_MESSAGE_BYTES - overhead) // 2)}
        transport.publish(OUTPUT, fits)
        with self.assertRaises(PermanentTransportError):
            transport.publish(OUTPUT, {"d": fits["d"] + "\u00e3"})
        self.assertEqual(len(sns.published), 1)

    def test_broker_content_rejection_is_permanent(self) -> None:
        for code in ("InvalidParameter", "InvalidParameterValue"):
            transport, _, sns = build()
            sns.failure = FakeClientError(code)
            with self.assertRaises(PermanentTransportError):
                transport.publish(OUTPUT, {"id": "e1"})

    def test_missing_topic_or_denied_publish_is_a_configuration_error(self) -> None:
        transport, _, sns = build()
        with self.assertRaises(TransportConfigurationError):
            transport.publish("other.topic", {})
        for code in ("AuthorizationError", "NotFound"):
            sns.failure = FakeClientError(code)
            with self.assertRaises(TransportConfigurationError):
                transport.publish(OUTPUT, {"id": "e1"})

    def test_throttling_is_transient(self) -> None:
        transport, _, sns = build()
        sns.failure = FakeClientError("Throttling")
        with self.assertRaises(TransportError) as ctx:
            transport.publish(OUTPUT, {"id": "e1"})
        self.assertIs(type(ctx.exception), TransportError)


class TestClientConstruction(unittest.TestCase):
    def test_adapter_uses_a_plain_lazy_boto3_import(self) -> None:
        tree = ast.parse(ADAPTER_FILE.read_text(encoding="utf-8"))
        top_level = {
            alias.name.split(".")[0]
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(name=node.module or "")])
        }
        self.assertNotIn("importlib", top_level)
        self.assertNotIn("boto3", top_level)
        lazy = [n for n in ast.walk(tree) if isinstance(n, ast.Import) and n.names[0].name == "boto3"]
        self.assertEqual(len(lazy), 1)
        forbidden = {"import_module", "__import__", "exec", "eval"}
        called = {
            getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(tree) if isinstance(n, ast.Call)
        }
        self.assertEqual(called & forbidden, set())

    def test_emulator_credentials_only_with_the_explicit_flag(self) -> None:
        from communication.adapters.outbound.aws_sqs_transport import client_arguments

        plain = client_arguments("us-east-1", "http://localhost:4566", local_emulator=False)
        self.assertEqual(plain, {"region_name": "us-east-1", "endpoint_url": "http://localhost:4566"})
        emulated = client_arguments("us-east-1", "http://localhost:4566", local_emulator=True)
        self.assertEqual(emulated["aws_access_key_id"], "test")
        self.assertEqual(client_arguments("eu-west-1", None, local_emulator=False), {"region_name": "eu-west-1"})

    def test_block_manifest_declares_boto3_as_optional(self) -> None:
        manifest = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["optional_dependencies"], ["boto3"])
        for name in ("AWS_REGION", "AWS_ENDPOINT_URL"):
            self.assertIn(name, manifest["configuration"]["environment_variables"])


def aws_config(**transport_overrides) -> dict:
    raw = json.loads((BLOCK_ROOT / "examples" / "minimal.config.json").read_text(encoding="utf-8"))
    raw["transport"] = {
        "backend": "aws_sqs_sns",
        "queue_urls": {SOURCE: QUEUE_URL},
        "dlq_urls": {SOURCE: DLQ_URL},
        "topic_arns": {OUTPUT: TOPIC_ARN},
    }
    raw["transport"].update(transport_overrides)
    return raw


class TestLoaderForAws(unittest.TestCase):
    def test_complete_aws_transport_is_accepted(self) -> None:
        transport = validate_config(aws_config(local_emulator=True))["transport"]
        self.assertEqual(transport["dlq_urls"], {SOURCE: DLQ_URL})
        self.assertIs(transport["local_emulator"], True)

    def test_local_emulator_defaults_to_false(self) -> None:
        self.assertIs(validate_config(aws_config())["transport"]["local_emulator"], False)

    def test_aws_backend_requires_queue_dlq_and_topic_wiring(self) -> None:
        for key in ("queue_urls", "dlq_urls", "topic_arns"):
            with self.assertRaises(ConfigurationError, msg=key):
                validate_config(aws_config(**{key: {}}))

    def test_backend_from_environment_gets_the_same_check(self) -> None:
        raw = json.loads((BLOCK_ROOT / "examples" / "minimal.config.json").read_text(encoding="utf-8"))
        with self.assertRaises(ConfigurationError):
            validate_config(raw, {"COMMUNICATION_TRANSPORT_BACKEND": "aws_sqs_sns"})

    def test_hostile_transport_values_raise_only_configuration_errors(self) -> None:
        hostile = [
            {"queue_urls": [QUEUE_URL]},
            {"queue_urls": {SOURCE: 5}},
            {"dlq_urls": "x"},
            {"topic_arns": {OUTPUT: None}},
            {"local_emulator": 1},
            {"local_emulator": "true"},
            {"aws_region": 7},
            {"aws_endpoint_url": "ftp://x"},
            {"unknown_key": 1},
            {"backend": ["http"]},
        ]
        for override in hostile:
            with self.assertRaises(ConfigurationError, msg=str(override)):
                validate_config(aws_config(**override))


class TestWorkerOverAws(unittest.TestCase):
    def test_poison_body_is_dead_lettered_once_and_good_message_flows(self) -> None:
        config, templates = load_config_and_templates(BLOCK_ROOT / "examples" / "minimal.config.json", {})
        transport, sqs, sns = build()
        good = {
            "specversion": "1.0",
            "id": "e1",
            "source": "urn:block:ingestion:product-example",
            "type": "example.analysis.decided.v1",
            "data": {"order_id": "o1", "amount_cents": 100, "decision": "approved", "contact": {"email": "u@example.com"}},
        }
        sqs.messages = [sqs_message("r-bad", "{not json"), sqs_message("r-good", json.dumps(good))]
        state = ResilienceStateMachine(ExponentialBackoff(1, 8), {})
        worker = CommunicationWorker(config, templates, transport, state, _SilentLogger(), sleep_fn=lambda _: None)

        worker.poll_once()

        self.assertEqual([c["MessageBody"] for c in sqs.named("send_message")], ["{not json"])
        self.assertEqual([c["ReceiptHandle"] for c in sqs.named("delete_message")], ["r-bad", "r-good"])
        self.assertEqual(len(sns.published), 1)
        counters = state.snapshot()["counters"]
        self.assertEqual(counters["dead_lettered"], 1)
        self.assertEqual(counters["acked"], 1)


class _SilentLogger:
    def log(self, level, message, event=None, **fields) -> None:
        return


if __name__ == "__main__":
    unittest.main()
