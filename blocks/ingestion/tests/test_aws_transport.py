"""AWS SQS/SNS adapter tests driven by fake clients; no network and no boto3 required."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from ingestion.adapters.outbound.aws_sqs_transport import MAX_MESSAGE_BYTES, AwsSqsSnsTransport
from ingestion.adapters.outbound.http_adapters import HttpEventTransport
from ingestion.config.loader import ConfigurationError, validate_config
from ingestion.domain.errors import PermanentTransportError, TransportConfigurationError, TransportError
from tests.test_worker_resilience import ScriptedDestination, WorkerHarness, message

BLOCK_ROOT = Path(__file__).resolve().parents[1]
TOPIC = "orders.channel-a"
OUTPUT = "analyses.decided"
QUEUE_URL = "https://sqs.example/queue"
DLQ_URL = "https://sqs.example/queue-dlq"
TOPIC_ARN = "arn:aws:sns:us-east-1:000000000000:analyses-decided"


class FakeClientError(Exception):
    """Shaped like botocore ClientError: carries ``response['Error']['Code']``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": code}}


class FakeSqs:
    def __init__(self, bodies: list[str] | None = None) -> None:
        self.pending = [
            {"ReceiptHandle": f"rh-{i}", "Body": body, "Attributes": {"ApproximateReceiveCount": "2"}}
            for i, body in enumerate(bodies or [])
        ]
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
        return {"Attributes": {"QueueArn": "arn"}}

    def receive_message(self, **kwargs) -> dict:
        self._record("receive_message", kwargs)
        batch, self.pending = self.pending, []
        return {"Messages": batch} if batch else {}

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


def build(sqs: FakeSqs, sns: FakeSns | None = None, wait_seconds: float = 1.0) -> AwsSqsSnsTransport:
    return AwsSqsSnsTransport(
        queue_urls={TOPIC: QUEUE_URL},
        dlq_urls={TOPIC: DLQ_URL},
        topic_arns={OUTPUT: TOPIC_ARN},
        wait_seconds=wait_seconds,
        sqs_client=sqs,
        sns_client=sns or FakeSns(),
    )


def event_body(eid: str) -> str:
    return json.dumps(message(eid)["event"])


class TestRead(unittest.TestCase):
    def test_invalid_bodies_do_not_poison_the_batch(self) -> None:
        sqs = FakeSqs(["{not json", "[1, 2]", event_body("3")])
        batch = build(sqs).read(TOPIC, 10)
        self.assertEqual([m["receipt"] for m in batch], ["rh-0", "rh-1", "rh-2"])
        self.assertEqual([isinstance(m["event"], dict) for m in batch], [False, False, True])
        self.assertEqual(batch[2]["deliveries"], 2)

    def test_sns_envelope_is_unwrapped(self) -> None:
        envelope = json.dumps({"TopicArn": TOPIC_ARN, "Message": event_body("1")})
        batch = build(FakeSqs([envelope])).read(TOPIC, 10)
        self.assertEqual(batch[0]["event"]["id"], "1")

    def test_unreadable_receive_count_counts_as_first_delivery(self) -> None:
        for attributes in ({"ApproximateReceiveCount": "many"}, {"ApproximateReceiveCount": None}, {}):
            sqs = FakeSqs([event_body("1"), event_body("2")])
            sqs.pending[0]["Attributes"] = attributes
            batch = build(sqs).read(TOPIC, 10)
            self.assertEqual([m["deliveries"] for m in batch], [1, 2], attributes)
            self.assertEqual([m["event"]["id"] for m in batch], ["1", "2"], attributes)

    def test_long_polling_uses_configured_wait_rounded_up_and_capped(self) -> None:
        for configured, expected in ((0.2, 1), (1.5, 2), (20, 20), (0, 1)):
            sqs = FakeSqs()
            build(sqs, wait_seconds=configured).read(TOPIC, 10)
            self.assertEqual(sqs.named("receive_message")[0]["WaitTimeSeconds"], expected, configured)

    def test_batch_size_is_clamped_to_the_sqs_limit(self) -> None:
        for requested, expected in ((0, 1), (1, 1), (10, 10), (50, 10)):
            sqs = FakeSqs()
            build(sqs).read(TOPIC, requested)
            self.assertEqual(sqs.named("receive_message")[0]["MaxNumberOfMessages"], expected, requested)

    def test_unknown_topic_is_a_configuration_error(self) -> None:
        transport = build(FakeSqs())
        for call in (
            lambda: transport.read("other.topic", 1),
            lambda: transport.subscribe("other.topic", 5, 30),
            lambda: transport.ack("other.topic", "rh"),
            lambda: transport.nack("other.topic", ["rh"], "why"),
            lambda: transport.publish("other.topic", {}),
        ):
            with self.assertRaises(TransportConfigurationError):
                call()

    def test_errors_are_classified(self) -> None:
        cases = (
            (FakeClientError("AccessDenied"), TransportConfigurationError),
            (FakeClientError("AWS.SimpleQueueService.NonExistentQueue"), TransportConfigurationError),
            (FakeClientError("ThrottlingException"), TransportError),
            (ConnectionError("reset"), TransportError),
        )
        for failure, expected in cases:
            sqs = FakeSqs()
            sqs.failures["receive_message"] = failure
            with self.assertRaises(expected) as caught:
                build(sqs).read(TOPIC, 1)
            self.assertIs(type(caught.exception), expected, failure)


class TestAckAndNack(unittest.TestCase):
    def test_ack_with_expired_receipt_returns_false(self) -> None:
        for code in ("ReceiptHandleIsInvalid", "InvalidParameterValue"):
            sqs = FakeSqs()
            sqs.failures["delete_message"] = FakeClientError(code)
            self.assertFalse(build(sqs).ack(TOPIC, "rh-expired"))

    def test_ack_deletes_and_returns_true(self) -> None:
        sqs = FakeSqs()
        self.assertTrue(build(sqs).ack(TOPIC, "rh-0"))
        self.assertEqual(sqs.named("delete_message"), [{"QueueUrl": QUEUE_URL, "ReceiptHandle": "rh-0"}])

    def test_permanent_nack_moves_the_unchanged_body_to_the_dlq_then_deletes(self) -> None:
        body = "{not json"
        sqs = FakeSqs([body])
        transport = build(sqs)
        transport.read(TOPIC, 10)
        transport.nack(TOPIC, ["rh-0"], "invalid message body", permanent=True)
        sent = sqs.named("send_message")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["QueueUrl"], DLQ_URL)
        self.assertEqual(sent[0]["MessageBody"], body)
        self.assertEqual(
            sent[0]["MessageAttributes"]["rejectionreason"],
            {"DataType": "String", "StringValue": "invalid message body"},
        )
        self.assertEqual(sqs.named("delete_message"), [{"QueueUrl": QUEUE_URL, "ReceiptHandle": "rh-0"}])
        self.assertEqual(sqs.named("change_message_visibility"), [])
        names = [name for name, _ in sqs.calls]
        self.assertLess(names.index("send_message"), names.index("delete_message"))

    def test_permanent_nack_keeps_the_message_when_the_dlq_send_fails(self) -> None:
        sqs = FakeSqs([event_body("1")])
        transport = build(sqs)
        transport.read(TOPIC, 10)
        sqs.failures["send_message"] = FakeClientError("ThrottlingException")
        with self.assertRaises(TransportError):
            transport.nack(TOPIC, ["rh-0"], "why", permanent=True)
        self.assertEqual(sqs.named("delete_message"), [])

    def test_temporary_nack_sets_visibility_from_the_delay(self) -> None:
        sqs = FakeSqs()
        build(sqs).nack(TOPIC, ["rh-0", "rh-1"], "later", delay_seconds=1.2)
        self.assertEqual([c["VisibilityTimeout"] for c in sqs.named("change_message_visibility")], [2, 2])

    def test_temporary_nack_ignores_expired_receipts(self) -> None:
        sqs = FakeSqs()
        sqs.failures["change_message_visibility"] = FakeClientError("MessageNotInflight")
        build(sqs).nack(TOPIC, ["rh-0", "rh-1"], "later")
        self.assertEqual(len(sqs.named("change_message_visibility")), 2)


class TestPublish(unittest.TestCase):
    def test_publish_sends_unescaped_utf8_json(self) -> None:
        sns = FakeSns()
        self.assertIsNone(build(FakeSqs(), sns).publish(OUTPUT, {"name": "ação"}))
        self.assertEqual(sns.published, [{"TopicArn": TOPIC_ARN, "Message": '{"name": "ação"}'}])

    def test_oversize_message_is_permanent_and_never_sent(self) -> None:
        sns = FakeSns()
        overhead = len(json.dumps({"p": ""}).encode("utf-8"))
        fits = {"p": "é" * ((MAX_MESSAGE_BYTES - overhead) // 2)}
        build(FakeSqs(), sns).publish(OUTPUT, fits)
        with self.assertRaises(PermanentTransportError):
            build(FakeSqs(), sns).publish(OUTPUT, {"p": fits["p"] + "é"})
        self.assertEqual(len(sns.published), 1)
        self.assertEqual(MAX_MESSAGE_BYTES, 262144)

    def test_broker_rejection_of_content_is_permanent(self) -> None:
        sns = FakeSns()
        sns.failure = FakeClientError("InvalidParameter")
        with self.assertRaises(PermanentTransportError):
            build(FakeSqs(), sns).publish(OUTPUT, {})

    def test_message_too_long_reported_by_the_broker_is_permanent(self) -> None:
        sns = FakeSns()
        sns.failure = FakeClientError("MessageTooLong")
        with self.assertRaises(PermanentTransportError):
            build(FakeSqs(), sns).publish(OUTPUT, {})

    def test_throttling_is_transient_and_access_denied_is_configuration(self) -> None:
        for code, expected in (("Throttling", TransportError), ("AuthorizationError", TransportConfigurationError)):
            sns = FakeSns()
            sns.failure = FakeClientError(code)
            with self.assertRaises(expected) as caught:
                build(FakeSqs(), sns).publish(OUTPUT, {})
            self.assertIs(type(caught.exception), expected)


class TestHttpTransportPermanentRejection(unittest.TestCase):
    def test_content_rejected_by_the_broker_is_permanent(self) -> None:
        from ingestion.adapters.outbound import http_adapters

        original = http_adapters.request_json
        self.addCleanup(setattr, http_adapters, "request_json", original)
        for status in (400, 413):
            http_adapters.request_json = lambda *args, _s=status, **kwargs: (_s, None, {})
            with self.assertRaises(PermanentTransportError):
                HttpEventTransport("http://127.0.0.1:1", "sub").publish(OUTPUT, {})
        http_adapters.request_json = lambda *args, **kwargs: (503, None, {})
        with self.assertRaises(TransportError):
            HttpEventTransport("http://127.0.0.1:1", "sub").publish(OUTPUT, {})


class TestWorkerWithPermanentErrors(unittest.TestCase):
    def test_non_object_event_is_dead_lettered_once_and_batch_continues(self) -> None:
        poison = {"receipt": "r-poison", "deliveries": 1, "event": None}
        harness = WorkerHarness([poison, message("2")], ScriptedDestination())
        harness.poll()
        self.assertEqual(harness.transport.dead, [("r-poison", "invalid message body")])
        self.assertEqual(harness.transport.acked, ["r-2"])
        self.assertEqual(harness.snapshot["counters"]["dead_lettered"], 1)
        self.assertEqual(harness.sleeps, [])

    def test_output_rejected_as_permanent_dead_letters_the_input_without_pause(self) -> None:
        harness = WorkerHarness([message("1"), message("2")], ScriptedDestination())
        real_publish = harness.transport.publish

        def publish(topic: str, event: dict):
            if event["data"]["order_id"] == "ord-1":
                raise PermanentTransportError("message exceeds 262144 bytes")
            return real_publish(topic, event)

        harness.transport.publish = publish
        harness.poll()
        self.assertEqual(harness.transport.dead, [("r-1", "output rejected by transport")])
        self.assertEqual(harness.transport.acked, ["r-2"])
        self.assertEqual(harness.sleeps, [])


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def log(self, level: str, message: str, event=None, **fields) -> None:
        self.records.append((level, message))


class TestConfigurationErrorIsLoud(unittest.TestCase):
    def failing_read(self, error: Exception) -> list[tuple[str, str]]:
        harness = WorkerHarness([], ScriptedDestination())
        logger = RecordingLogger()
        harness.worker._logger = logger

        def read(topic: str, max_messages: int):
            raise error

        harness.transport.read = read
        harness.poll()
        self.assertEqual(harness.snapshot["dependencies"]["transport"], "unavailable")
        return logger.records

    def test_configuration_error_degrades_health_and_logs_at_error_level(self) -> None:
        self.assertIn(("error", "worker paused"), self.failing_read(TransportConfigurationError("AccessDenied")))

    def test_transient_error_logs_at_warn_level(self) -> None:
        self.assertIn(("warn", "worker paused"), self.failing_read(TransportError("throttled")))


class TestLoaderForAwsBackend(unittest.TestCase):
    def config(self, **transport) -> dict:
        raw = json.loads((BLOCK_ROOT / "examples/minimal.config.json").read_text(encoding="utf-8"))
        raw["transport"] = {
            "backend": "aws_sqs_sns",
            "queue_urls": {TOPIC: QUEUE_URL},
            "dlq_urls": {TOPIC: DLQ_URL},
            "topic_arns": {OUTPUT: TOPIC_ARN},
            **transport,
        }
        return raw

    def test_complete_aws_config_is_accepted_with_emulator_off_by_default(self) -> None:
        loaded = validate_config(self.config())
        self.assertEqual(loaded["transport"]["dlq_urls"], {TOPIC: DLQ_URL})
        self.assertIs(loaded["transport"]["local_emulator"], False)

    def test_every_input_topic_needs_queue_and_dlq_and_output_needs_arn(self) -> None:
        for missing in ("queue_urls", "dlq_urls", "topic_arns"):
            with self.assertRaises(ConfigurationError, msg=missing):
                validate_config(self.config(**{missing: {}}))

    def test_local_emulator_must_be_boolean(self) -> None:
        self.assertIs(validate_config(self.config(local_emulator=True))["transport"]["local_emulator"], True)
        for bad in (1, "true", None):
            with self.assertRaises(ConfigurationError):
                validate_config(self.config(local_emulator=bad))

    def test_url_maps_must_be_string_maps(self) -> None:
        for bad in ([], {TOPIC: 1}, "x"):
            with self.assertRaises(ConfigurationError):
                validate_config(self.config(dlq_urls=bad))

    def test_batch_limit_is_ten_on_aws_and_hundred_on_http(self) -> None:
        raw = self.config()
        raw["polling"] = {"max_messages": 11}
        with self.assertRaises(ConfigurationError):
            validate_config(raw)
        raw["polling"] = {"max_messages": 10}
        raw["inputs"][0]["batch_size"] = 11
        with self.assertRaises(ConfigurationError):
            validate_config(raw)
        http = json.loads((BLOCK_ROOT / "examples/minimal.config.json").read_text(encoding="utf-8"))
        http["polling"] = {"max_messages": 100}
        self.assertEqual(validate_config(http)["polling"]["max_messages"], 100)

    def test_env_backend_override_is_validated_the_same_way(self) -> None:
        raw = json.loads((BLOCK_ROOT / "examples/minimal.config.json").read_text(encoding="utf-8"))
        with self.assertRaises(ConfigurationError):
            validate_config(raw, {"INGESTION_TRANSPORT_BACKEND": "aws_sqs_sns"})

    def test_schema_declares_the_aws_properties(self) -> None:
        schema = json.loads((BLOCK_ROOT / "contracts/config.schema.json").read_text(encoding="utf-8"))
        props = schema["properties"]["transport"]["properties"]
        self.assertEqual(props["local_emulator"], {"type": "boolean", "default": False})
        self.assertEqual(props["dlq_urls"], props["queue_urls"])


class TestClientConstruction(unittest.TestCase):
    def test_emulator_credentials_only_with_the_explicit_flag(self) -> None:
        from ingestion.adapters.outbound.aws_sqs_transport import client_arguments

        plain = client_arguments("us-east-1", "http://127.0.0.1:4566", local_emulator=False)
        self.assertEqual(plain, {"region_name": "us-east-1", "endpoint_url": "http://127.0.0.1:4566"})
        emulated = client_arguments("us-east-1", "http://127.0.0.1:4566", local_emulator=True)
        self.assertEqual(emulated["aws_access_key_id"], "test")
        self.assertEqual(client_arguments("eu-west-1", None, local_emulator=False), {"region_name": "eu-west-1"})

    def test_no_dynamic_import_in_the_adapter(self) -> None:
        source = (BLOCK_ROOT / "ingestion/adapters/outbound/aws_sqs_transport.py").read_text(encoding="utf-8")
        self.assertNotIn("importlib", source)
        self.assertIn("import boto3", source)

    def test_block_declares_boto3_as_optional_dependency(self) -> None:
        block = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
        self.assertEqual(block["optional_dependencies"], ["boto3"])
        for name in ("AWS_REGION", "AWS_ENDPOINT_URL"):
            self.assertIn(name, block["configuration"]["environment_variables"])


if __name__ == "__main__":
    unittest.main()
