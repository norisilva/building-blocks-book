"""Regression tests for the optional AWS SQS/SNS adapter, driven by fake client objects."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from distributor.__main__ import main
from distributor.adapters.outbound.aws_sqs_transport import AwsSqsSnsTransport
from distributor.application.worker import DistributorWorker
from distributor.bootstrap import build_app
from distributor.config.loader import ConfigurationError, validate_config
from distributor.domain.errors import PermanentTransportError, TransportConfigurationError, TransportError
from distributor.domain.projection import MAX_EVENT_BYTES
from distributor.domain.resilience import ExponentialBackoff, ResilienceStateMachine

TOPIC = "analyses.decided"
QUEUE_URL = "https://sqs.local/000000000000/distributor-analyses"
DLQ_URL = "https://sqs.local/000000000000/distributor-analyses-dlq"
TARGET = "accounting.entries"
TARGET_ARN = "arn:aws:sns:us-east-1:000000000000:accounting-entries"
EVENT = {"specversion": "1.0", "id": "evt-1", "type": "example.v1", "source": "/tests", "data": {"name": "José"}}
ADAPTER_FILE = Path(__file__).resolve().parents[1] / "distributor" / "adapters" / "outbound" / "aws_sqs_transport.py"


class FakeClientError(Exception):
    """Shaped like botocore ClientError without importing botocore."""

    def __init__(self, code: str) -> None:
        super().__init__(f"An error occurred ({code})")
        self.response = {"Error": {"Code": code}}


class FakeSqs:
    def __init__(self, messages: list[dict] | None = None) -> None:
        self.messages = messages or []
        self.calls: list[tuple[str, dict]] = []
        self.errors: dict[str, Exception] = {}

    def _record(self, name: str, kwargs: dict) -> None:
        self.calls.append((name, kwargs))
        if name in self.errors:
            raise self.errors[name]

    def named(self, name: str) -> list[dict]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def get_queue_attributes(self, **kwargs):
        self._record("get_queue_attributes", kwargs)
        return {"Attributes": {"QueueArn": "arn:aws:sqs:us-east-1:000000000000:q"}}

    def receive_message(self, **kwargs):
        self._record("receive_message", kwargs)
        return {"Messages": self.messages} if self.messages else {}

    def delete_message(self, **kwargs):
        self._record("delete_message", kwargs)
        return {}

    def send_message(self, **kwargs):
        self._record("send_message", kwargs)
        return {"MessageId": "dlq-1"}

    def change_message_visibility(self, **kwargs):
        self._record("change_message_visibility", kwargs)
        return {}


class FakeSns:
    def __init__(self) -> None:
        self.published: list[dict] = []
        self.error: Exception | None = None

    def publish(self, **kwargs):
        if self.error:
            raise self.error
        self.published.append(kwargs)
        return {"MessageId": "sns-1"}


def sqs_message(receipt: str, body: str, receive_count: int = 1) -> dict:
    return {"ReceiptHandle": receipt, "Body": body, "Attributes": {"ApproximateReceiveCount": str(receive_count)}}


def sns_envelope(event: dict) -> str:
    return json.dumps({"Type": "Notification", "TopicArn": "arn:aws:sns:x", "Message": json.dumps(event)})


def build(sqs: FakeSqs | None = None, sns: FakeSns | None = None, on_rejected=None) -> AwsSqsSnsTransport:
    return AwsSqsSnsTransport(
        queue_urls={TOPIC: QUEUE_URL},
        dlq_urls={TOPIC: DLQ_URL},
        topic_arns={TARGET: TARGET_ARN},
        sqs_client=sqs or FakeSqs(),
        sns_client=sns or FakeSns(),
        on_rejected=on_rejected,
    )


class TestRead(unittest.TestCase):
    def test_reads_plain_and_sns_wrapped_events(self) -> None:
        sqs = FakeSqs([sqs_message("r1", json.dumps(EVENT), 3), sqs_message("r2", sns_envelope(EVENT))])
        batch = build(sqs).read(TOPIC, 10, 5)
        self.assertEqual([m["receipt"] for m in batch], ["r1", "r2"])
        self.assertEqual([m["event"] for m in batch], [EVENT, EVENT])
        self.assertEqual(batch[0]["deliveries"], 3)

    def test_unreadable_receive_count_falls_back_to_one_delivery(self) -> None:
        for raw in ("abc", "", None, "1.5", [2]):
            item = {"ReceiptHandle": "r1", "Body": json.dumps(EVENT), "Attributes": {"ApproximateReceiveCount": raw}}
            sqs = FakeSqs([item])
            batch = build(sqs).read(TOPIC, 10, 5)
            self.assertEqual([m["receipt"] for m in batch], ["r1"], raw)
            self.assertEqual(batch[0]["deliveries"], 1, raw)
            self.assertEqual(sqs.named("send_message"), [], raw)

    def test_missing_or_malformed_attributes_fall_back_to_one_delivery(self) -> None:
        for attributes in (None, "x", []):
            item = {"ReceiptHandle": "r1", "Body": json.dumps(EVENT), "Attributes": attributes}
            batch = build(FakeSqs([item])).read(TOPIC, 10, 5)
            self.assertEqual(batch[0]["deliveries"], 1, attributes)

    def test_invalid_bodies_are_rejected_one_by_one_and_the_rest_is_returned(self) -> None:
        bodies = ["{not json", json.dumps([1, 2]), sns_envelope(EVENT)[:-1], json.dumps({"TopicArn": "a", "Message": "x"})]
        sqs = FakeSqs([sqs_message(f"bad{i}", body) for i, body in enumerate(bodies)] + [sqs_message("good", json.dumps(EVENT))])
        rejected: list[tuple[str, str]] = []
        batch = build(sqs, on_rejected=lambda topic, reason: rejected.append((topic, reason))).read(TOPIC, 10, 0)
        self.assertEqual([m["receipt"] for m in batch], ["good"])
        self.assertEqual([c["MessageBody"] for c in sqs.named("send_message")], bodies)
        self.assertTrue(all(c["QueueUrl"] == DLQ_URL for c in sqs.named("send_message")))
        self.assertEqual([c["ReceiptHandle"] for c in sqs.named("delete_message")], ["bad0", "bad1", "bad2", "bad3"])
        self.assertEqual(len(rejected), 4)
        self.assertEqual({topic for topic, _ in rejected}, {TOPIC})

    def test_undecodable_bodies_never_take_the_good_messages_down(self) -> None:
        deep = "[" * 200000 + "]" * 200000
        poisons = [
            deep,
            json.dumps({"TopicArn": "a", "Message": 5}),
            json.dumps({"TopicArn": "a", "Message": None}),
            json.dumps({"TopicArn": "a", "Message": deep}),
        ]
        for poison in poisons:
            with self.subTest(poison[:40]):
                good = json.dumps(EVENT)
                sqs = FakeSqs([sqs_message("good1", good), sqs_message("poison", poison), sqs_message("good2", good)])
                rejected: list[tuple[str, str]] = []
                batch = build(sqs, on_rejected=lambda topic, reason: rejected.append((topic, reason))).read(TOPIC, 10, 0)
                self.assertEqual([m["receipt"] for m in batch], ["good1", "good2"])
                self.assertEqual([c["MessageBody"] for c in sqs.named("send_message")], [poison])
                self.assertEqual([c["ReceiptHandle"] for c in sqs.named("delete_message")], ["poison"])
                self.assertEqual(len(rejected), 1)

    def test_long_polling_uses_the_wait_rounded_up_and_capped(self) -> None:
        for wait_seconds, expected in ((0, 0), (0.2, 1), (1, 1), (4.1, 5), (20, 20), (90, 20)):
            sqs = FakeSqs()
            build(sqs).read(TOPIC, 10, wait_seconds)
            self.assertEqual(sqs.named("receive_message")[0]["WaitTimeSeconds"], expected, wait_seconds)

    def test_batch_size_is_clamped_to_the_sqs_limits(self) -> None:
        for requested, expected in ((0, 1), (1, 1), (7, 7), (10, 10), (100, 10)):
            sqs = FakeSqs()
            build(sqs).read(TOPIC, requested, 0)
            self.assertEqual(sqs.named("receive_message")[0]["MaxNumberOfMessages"], expected, requested)

    def test_empty_queue_returns_an_empty_batch(self) -> None:
        self.assertEqual(build().read(TOPIC, 10, 0), [])


class TestAckAndNack(unittest.TestCase):
    def test_ack_deletes_the_message(self) -> None:
        sqs = FakeSqs()
        self.assertTrue(build(sqs).ack(TOPIC, "r1"))
        self.assertEqual(sqs.named("delete_message"), [{"QueueUrl": QUEUE_URL, "ReceiptHandle": "r1"}])

    def test_expired_receipt_on_ack_returns_false(self) -> None:
        for code in ("ReceiptHandleIsInvalid", "AWS.SimpleQueueService.MessageNotInflight", "InvalidParameterValue"):
            sqs = FakeSqs()
            sqs.errors["delete_message"] = FakeClientError(code)
            self.assertFalse(build(sqs).ack(TOPIC, "old"), code)

    def test_permanent_nack_moves_the_unchanged_body_to_the_dlq_and_deletes(self) -> None:
        body = json.dumps(EVENT, ensure_ascii=False)
        sqs = FakeSqs([sqs_message("r1", body)])
        transport = build(sqs)
        transport.read(TOPIC, 10, 0)
        self.assertEqual(transport.nack(TOPIC, ["r1"], "missing field amount", permanent=True), 1)
        sent = sqs.named("send_message")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["QueueUrl"], DLQ_URL)
        self.assertEqual(sent[0]["MessageBody"], body)
        self.assertEqual(
            sent[0]["MessageAttributes"]["rejectionreason"],
            {"DataType": "String", "StringValue": "missing field amount"},
        )
        self.assertEqual(sqs.named("delete_message"), [{"QueueUrl": QUEUE_URL, "ReceiptHandle": "r1"}])
        self.assertEqual(sqs.named("change_message_visibility"), [])

    def test_permanent_nack_never_makes_the_message_visible_again_at_once(self) -> None:
        sqs = FakeSqs()
        self.assertEqual(build(sqs).nack(TOPIC, ["never-read"], "poison", permanent=True), 0)
        self.assertEqual(sqs.named("change_message_visibility"), [])
        self.assertEqual(sqs.named("send_message"), [])

    def test_permanent_nack_keeps_the_message_when_the_dlq_refuses_it(self) -> None:
        sqs = FakeSqs([sqs_message("r1", json.dumps(EVENT))])
        sqs.errors["send_message"] = FakeClientError("ServiceUnavailable")
        transport = build(sqs)
        transport.read(TOPIC, 10, 0)
        with self.assertRaises(TransportError):
            transport.nack(TOPIC, ["r1"], "poison", permanent=True)
        self.assertEqual(sqs.named("delete_message"), [])

    def test_delayed_nack_sets_the_visibility_timeout(self) -> None:
        sqs = FakeSqs()
        self.assertEqual(build(sqs).nack(TOPIC, ["r1", "r2"], "broker down", delay_seconds=2.2), 2)
        self.assertEqual([c["VisibilityTimeout"] for c in sqs.named("change_message_visibility")], [3, 3])

    def test_delayed_nack_is_capped_at_the_sqs_maximum(self) -> None:
        sqs = FakeSqs()
        build(sqs).nack(TOPIC, ["r1"], "broker down", delay_seconds=10**6)
        self.assertEqual(sqs.named("change_message_visibility")[0]["VisibilityTimeout"], 43200)

    def test_delayed_nack_skips_expired_receipts(self) -> None:
        sqs = FakeSqs()
        sqs.errors["change_message_visibility"] = FakeClientError("ReceiptHandleIsInvalid")
        self.assertEqual(build(sqs).nack(TOPIC, ["old1", "old2"], "broker down", delay_seconds=1), 0)
        self.assertEqual(len(sqs.named("change_message_visibility")), 2)

    def test_reason_attribute_is_never_empty_and_is_bounded(self) -> None:
        sqs = FakeSqs([sqs_message("r1", "{}"), sqs_message("r2", "{}")])
        transport = build(sqs)
        transport.read(TOPIC, 10, 0)
        transport.nack(TOPIC, ["r1"], "", permanent=True)
        transport.nack(TOPIC, ["r2"], "x" * 5000, permanent=True)
        reasons = [c["MessageAttributes"]["rejectionreason"]["StringValue"] for c in sqs.named("send_message")]
        self.assertEqual(reasons[0], "rejected")
        self.assertEqual(len(reasons[1]), 256)


class TestPublish(unittest.TestCase):
    def test_publishes_utf8_json_to_the_topic_arn(self) -> None:
        sns = FakeSns()
        self.assertIsNone(build(sns=sns).publish(TARGET, EVENT))
        self.assertEqual(sns.published[0]["TopicArn"], TARGET_ARN)
        self.assertIn("José", sns.published[0]["Message"])
        self.assertEqual(json.loads(sns.published[0]["Message"]), EVENT)

    def test_size_limit_is_counted_in_utf8_bytes_before_calling_sns(self) -> None:
        sns = FakeSns()
        overhead = len(json.dumps({"data": ""}, ensure_ascii=False).encode("utf-8"))
        fitting = {"data": "é" * ((MAX_EVENT_BYTES - overhead) // 2)}
        build(sns=sns).publish(TARGET, fitting)
        self.assertEqual(len(sns.published), 1)
        with self.assertRaises(PermanentTransportError):
            build(sns=sns).publish(TARGET, {"data": fitting["data"] + "é"})
        self.assertEqual(len(sns.published), 1)

    def test_unserializable_event_is_a_permanent_error(self) -> None:
        with self.assertRaises(PermanentTransportError):
            build().publish(TARGET, {"data": float("nan")})

    def test_content_rejected_by_sns_is_permanent(self) -> None:
        for code in ("InvalidParameter", "InvalidParameterValue"):
            sns = FakeSns()
            sns.error = FakeClientError(code)
            with self.assertRaises(PermanentTransportError, msg=code):
                build(sns=sns).publish(TARGET, EVENT)

    def test_message_too_long_from_sns_is_permanent(self) -> None:
        sns = FakeSns()
        sns.error = FakeClientError("MessageTooLong")
        with self.assertRaises(PermanentTransportError):
            build(sns=sns).publish(TARGET, EVENT)

    def test_message_too_long_outside_publish_stays_transient(self) -> None:
        sqs = FakeSqs()
        sqs.errors["receive_message"] = FakeClientError("MessageTooLong")
        with self.assertRaises(TransportError) as caught:
            build(sqs).read(TOPIC, 10, 5)
        self.assertNotIsInstance(caught.exception, PermanentTransportError)


class TestErrorClassification(unittest.TestCase):
    def test_unknown_topic_is_a_configuration_error_in_every_operation(self) -> None:
        transport = build()
        operations = (
            lambda: transport.subscribe("orders.created", 5, 30),
            lambda: transport.read("orders.created", 10, 0),
            lambda: transport.ack("orders.created", "r1"),
            lambda: transport.nack("orders.created", ["r1"], "x"),
            lambda: transport.publish("unknown.target", EVENT),
        )
        for operation in operations:
            with self.assertRaises(TransportConfigurationError):
                operation()

    def test_access_and_missing_resource_errors_are_configuration_errors(self) -> None:
        codes = ("AccessDenied", "AccessDeniedException", "AuthorizationError", "NotFound", "KMSAccessDenied",
                 "AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist", "InvalidClientTokenId")
        for code in codes:
            sqs, sns = FakeSqs(), FakeSns()
            sqs.errors["receive_message"] = FakeClientError(code)
            sns.error = FakeClientError(code)
            with self.assertRaises(TransportConfigurationError, msg=code):
                build(sqs).read(TOPIC, 10, 0)
            with self.assertRaises(TransportConfigurationError, msg=code):
                build(sns=sns).publish(TARGET, EVENT)

    def test_throttling_server_and_network_errors_are_transient(self) -> None:
        for error in (FakeClientError("Throttling"), FakeClientError("InternalError"), ConnectionError("reset")):
            sqs, sns = FakeSqs(), FakeSns()
            sqs.errors["receive_message"] = error
            sns.error = error
            for operation in (lambda: build(sqs).read(TOPIC, 10, 0), lambda: build(sns=sns).publish(TARGET, EVENT)):
                with self.assertRaises(TransportError) as caught:
                    operation()
                self.assertNotIsInstance(caught.exception, TransportConfigurationError)

    def test_subscribe_checks_source_queue_and_dlq(self) -> None:
        sqs = FakeSqs()
        build(sqs).subscribe(TOPIC, 5, 30)
        self.assertEqual([c["QueueUrl"] for c in sqs.named("get_queue_attributes")], [QUEUE_URL, DLQ_URL])


class TestClientConstruction(unittest.TestCase):
    def _fake_boto3(self) -> tuple[types.ModuleType, list[tuple[str, dict]]]:
        created: list[tuple[str, dict]] = []
        module = types.ModuleType("boto3")
        module.client = lambda service, **kwargs: created.append((service, kwargs)) or object()
        return module, created

    def _construct(self, **kwargs) -> list[tuple[str, dict]]:
        module, created = self._fake_boto3()
        with mock.patch.dict(sys.modules, {"boto3": module}):
            AwsSqsSnsTransport(queue_urls={TOPIC: QUEUE_URL}, dlq_urls={TOPIC: DLQ_URL}, topic_arns={}, **kwargs)
        return created

    def test_endpoint_url_alone_never_injects_credentials(self) -> None:
        created = self._construct(region="sa-east-1", endpoint_url="http://127.0.0.1:4566")
        self.assertEqual([service for service, _ in created], ["sqs", "sns"])
        for _, kwargs in created:
            self.assertEqual(kwargs, {"region_name": "sa-east-1", "endpoint_url": "http://127.0.0.1:4566"})

    def test_local_emulator_flag_enables_the_dummy_credentials(self) -> None:
        created = self._construct(endpoint_url="http://127.0.0.1:4566", local_emulator=True)
        for _, kwargs in created:
            self.assertEqual(kwargs["aws_access_key_id"], "test")
            self.assertEqual(kwargs["aws_secret_access_key"], "test")

    def test_missing_boto3_is_a_configuration_error(self) -> None:
        with mock.patch.dict(sys.modules, {"boto3": None}):
            with self.assertRaises(TransportConfigurationError):
                AwsSqsSnsTransport(queue_urls={TOPIC: QUEUE_URL}, dlq_urls={TOPIC: DLQ_URL}, topic_arns={})

    def test_adapter_uses_a_plain_lazy_import(self) -> None:
        source = ADAPTER_FILE.read_text(encoding="utf-8")
        for forbidden in ("importlib", "__import__", "exec(", "eval("):
            self.assertNotIn(forbidden, source)
        self.assertIn("        import boto3", source)

    def test_block_manifest_declares_the_optional_dependency(self) -> None:
        manifest = json.loads((ADAPTER_FILE.parents[3] / "block.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["optional_dependencies"], ["boto3"])
        for variable in ("AWS_REGION", "AWS_ENDPOINT_URL"):
            self.assertIn(variable, manifest["configuration"]["environment_variables"])


def aws_config(**transport_overrides) -> dict:
    transport = {
        "backend": "aws_sqs_sns",
        "queue_urls": {TOPIC: QUEUE_URL},
        "dlq_urls": {TOPIC: DLQ_URL},
        "topic_arns": {TARGET: TARGET_ARN},
    }
    transport.update(transport_overrides)
    return {
        "subscription": "distributor-tests",
        "transport": transport,
        "source": {"topic": TOPIC},
        "targets": [{"name": "accounting", "topic": TARGET, "event_type": "example.entry.requested.v1",
                     "mapping": {"reference": "$.order_id"}}],
    }


class TestAwsConfiguration(unittest.TestCase):
    def test_complete_aws_configuration_is_accepted(self) -> None:
        transport = validate_config(aws_config())["transport"]
        self.assertEqual(transport["dlq_urls"], {TOPIC: DLQ_URL})
        self.assertIs(transport["local_emulator"], False)

    def test_every_source_needs_a_queue_and_a_dlq(self) -> None:
        for override in ({"queue_urls": {}}, {"dlq_urls": {}}, {"dlq_urls": {"other.topic": DLQ_URL}}):
            with self.assertRaises(ConfigurationError, msg=override):
                validate_config(aws_config(**override))

    def test_fixed_target_topics_need_an_arn(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config(aws_config(topic_arns={}))

    def test_url_maps_must_be_objects_of_strings(self) -> None:
        for override in ({"queue_urls": [QUEUE_URL]}, {"dlq_urls": "x"}, {"topic_arns": {TARGET: 1}}, {"dlq_urls": {TOPIC: ""}}):
            with self.assertRaises(ConfigurationError, msg=override):
                validate_config(aws_config(**override))

    def test_local_emulator_must_be_a_boolean(self) -> None:
        self.assertIs(validate_config(aws_config(local_emulator=True))["transport"]["local_emulator"], True)
        for value in (1, "true", None):
            with self.assertRaises(ConfigurationError, msg=repr(value)):
                validate_config(aws_config(local_emulator=value))

    def test_batch_size_above_the_sqs_limit_is_rejected_for_aws_only(self) -> None:
        config = aws_config()
        config["polling"] = {"max_messages": 11}
        with self.assertRaises(ConfigurationError):
            validate_config(config)
        config["transport"] = {"backend": "http"}
        self.assertEqual(validate_config(config)["polling"]["max_messages"], 11)

    def test_http_backend_needs_no_aws_maps(self) -> None:
        config = aws_config()
        config["transport"] = {}
        self.assertEqual(validate_config(config)["transport"]["dlq_urls"], {})

    def test_schema_declares_the_aws_properties(self) -> None:
        schema = json.loads((ADAPTER_FILE.parents[3] / "contracts" / "config.schema.json").read_text(encoding="utf-8"))
        properties = schema["properties"]["transport"]["properties"]
        self.assertEqual(properties["local_emulator"]["type"], "boolean")
        self.assertEqual(properties["dlq_urls"]["type"], "object")


class TestBootstrapWiring(unittest.TestCase):
    def test_invalid_message_rejected_by_the_adapter_is_counted_once(self) -> None:
        sqs = FakeSqs([sqs_message("bad", "{not json")])
        clients = {"sqs": sqs, "sns": FakeSns()}
        module = types.ModuleType("boto3")
        module.client = lambda service, **kwargs: clients[service]
        with mock.patch.dict(sys.modules, {"boto3": module}):
            server, worker, _ = build_app(validate_config(aws_config()), "127.0.0.1", 0)
        try:
            worker.poll_once()
            counters = server.state.snapshot()["counters"]
        finally:
            server.server_close()
        self.assertEqual(counters["dead_lettered"], 1)
        self.assertEqual(len(sqs.named("send_message")), 1)


class TestEntryPoint(unittest.TestCase):
    def test_missing_boto3_ends_with_the_invalid_configuration_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            config_path = Path(folder) / "distributor.json"
            config_path.write_text(json.dumps(aws_config()), encoding="utf-8")
            stderr = io.StringIO()
            with mock.patch.dict(sys.modules, {"boto3": None}), mock.patch.dict(os.environ, {"DISTRIBUTOR_PORT": "0"}):
                with contextlib.redirect_stderr(stderr):
                    exit_code = main(["--config", str(config_path)])
        self.assertEqual(exit_code, 2)
        lines = stderr.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["message"], "invalid configuration")
        self.assertIn("boto3 is required", record["detail"])


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str, dict]] = []

    def log(self, level: str, message: str, event=None, **fields) -> None:
        self.records.append((level, message, fields))


class TestWorkerOverAws(unittest.TestCase):
    def _worker(self, sqs: FakeSqs, sns: FakeSns):
        self.sleeps: list[float] = []
        self.logger = RecordingLogger()
        state = ResilienceStateMachine(ExponentialBackoff(1, 60))
        worker = DistributorWorker(validate_config(aws_config()), build(sqs, sns), state, self.logger, sleep_fn=self.sleeps.append)
        return worker, state

    def test_poison_goes_to_the_dlq_once_and_good_messages_are_published(self) -> None:
        good = {**EVENT, "data": {"order_id": "ord-1"}}
        poison = {**EVENT, "id": "evt-2", "data": {}}
        sqs = FakeSqs([sqs_message("r1", json.dumps(poison)), sqs_message("r2", json.dumps(good))])
        sns = FakeSns()
        worker, state = self._worker(sqs, sns)

        worker.poll_once()

        counters = state.snapshot()["counters"]
        self.assertEqual((counters["dead_lettered"], counters["acked"], counters["published"]), (1, 1, 1))
        self.assertEqual([c["MessageBody"] for c in sqs.named("send_message")], [json.dumps(poison)])
        self.assertEqual([c["ReceiptHandle"] for c in sqs.named("delete_message")], ["r1", "r2"])
        self.assertEqual(sqs.named("change_message_visibility"), [])

    def test_configuration_error_degrades_health_and_is_logged_as_error(self) -> None:
        sqs = FakeSqs()
        sqs.errors["receive_message"] = FakeClientError("AccessDenied")
        worker, state = self._worker(sqs, FakeSns())

        worker.poll_once()

        snapshot = state.snapshot()
        self.assertEqual(snapshot["status"], "unavailable")
        self.assertEqual(snapshot["dependencies"]["transport"], "unavailable")
        errors = [(message, fields) for level, message, fields in self.logger.records if level == "error"]
        self.assertEqual([message for message, _ in errors], ["transport configuration error"])
        self.assertIn("AccessDenied", errors[0][1]["detail"])

    def test_failing_queue_backs_off_instead_of_spinning(self) -> None:
        sqs = FakeSqs()
        sqs.errors["receive_message"] = FakeClientError("Throttling")
        worker, _ = self._worker(sqs, FakeSns())

        for _ in range(3):
            worker.poll_once()

        self.assertEqual(len(sqs.named("receive_message")), 1)
        self.assertEqual(len(self.sleeps), 2)
        self.assertTrue(all(seconds > 0 for seconds in self.sleeps))


if __name__ == "__main__":
    unittest.main()
