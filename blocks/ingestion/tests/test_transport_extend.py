"""Lease extension tests for both transport adapters: fake AWS clients and a local HTTP stub."""

from __future__ import annotations

import json
import unittest

from ingestion.adapters.outbound.aws_sqs_transport import MAX_VISIBILITY_SECONDS
from ingestion.adapters.outbound.http_adapters import HttpEventTransport
from ingestion.domain.errors import TransportConfigurationError, TransportError
from tests.test_aws_transport import QUEUE_URL, TOPIC, FakeClientError, FakeSqs, build
from tests.test_contracts import StubDestination

SUBSCRIPTION = "product-example"
EXTENSIONS_PATH = f"/v1/topics/{TOPIC}/subscriptions/{SUBSCRIPTION}/extensions"


class TestAwsExtend(unittest.TestCase):
    def test_extension_changes_the_visibility_of_each_receipt_rounded_up(self) -> None:
        sqs = FakeSqs()
        self.assertEqual(build(sqs).extend(TOPIC, ["rh-0", "rh-1"], 31.2), ["rh-0", "rh-1"])
        self.assertEqual(
            sqs.named("change_message_visibility"),
            [
                {"QueueUrl": QUEUE_URL, "ReceiptHandle": "rh-0", "VisibilityTimeout": 32},
                {"QueueUrl": QUEUE_URL, "ReceiptHandle": "rh-1", "VisibilityTimeout": 32},
            ],
        )

    def test_extension_is_capped_at_the_sqs_maximum(self) -> None:
        sqs = FakeSqs()
        build(sqs).extend(TOPIC, ["rh-0"], MAX_VISIBILITY_SECONDS + 600.0)
        self.assertEqual(MAX_VISIBILITY_SECONDS, 43200)
        self.assertEqual(sqs.named("change_message_visibility")[0]["VisibilityTimeout"], 43200)

    def test_invalid_or_expired_receipt_handle_is_not_extended(self) -> None:
        for code in ("ReceiptHandleIsInvalid", "InvalidParameterValue", "MessageNotInflight"):
            with self.subTest(code=code):
                sqs = FakeSqs()
                sqs.failures["change_message_visibility"] = FakeClientError(code)
                self.assertEqual(build(sqs).extend(TOPIC, ["rh-0"], 30.0), [])

    def test_throttling_is_a_transport_error_and_access_denied_a_configuration_error(self) -> None:
        for code, expected in (("ThrottlingException", TransportError), ("AccessDenied", TransportConfigurationError)):
            with self.subTest(code=code):
                sqs = FakeSqs()
                sqs.failures["change_message_visibility"] = FakeClientError(code)
                with self.assertRaises(TransportError) as caught:
                    build(sqs).extend(TOPIC, ["rh-0"], 30.0)
                self.assertIs(type(caught.exception), expected)

    def test_unknown_topic_is_a_configuration_error(self) -> None:
        with self.assertRaises(TransportConfigurationError):
            build(FakeSqs()).extend("other.topic", ["rh-0"], 30.0)


class TestHttpExtend(unittest.TestCase):
    def setUp(self) -> None:
        self.stub = StubDestination()
        self.addCleanup(self.stub.close)
        self.transport = HttpEventTransport(self.stub.base, SUBSCRIPTION)

    def answer(self, status: int, body: object) -> None:
        self.stub.answer = (status, json.dumps(body).encode("utf-8"))

    def test_extension_posts_receipts_and_seconds_and_returns_the_extended_ones(self) -> None:
        self.answer(200, {"extended": ["r-1"], "expired": ["r-2"]})
        self.assertEqual(self.transport.extend(TOPIC, ["r-1", "r-2"], 36.5), ["r-1"])
        (request,) = self.stub.requests
        self.assertEqual((request["method"], request["path"]), ("POST", EXTENSIONS_PATH))
        self.assertEqual(json.loads(request["body"]), {"receipts": ["r-1", "r-2"], "visibility_timeout_seconds": 36.5})

    def test_receipt_the_transport_did_not_name_is_not_extended(self) -> None:
        self.answer(200, {"extended": ["r-other"], "expired": []})
        self.assertEqual(self.transport.extend(TOPIC, ["r-1"], 30.0), [])

    def test_unexpected_body_or_status_is_a_transport_error(self) -> None:
        for status, body in ((200, {"extended": "r-1"}), (200, ["r-1"]), (503, {}), (404, {}), (405, {}), (422, {})):
            with self.subTest(status=status, body=body):
                self.answer(status, body)
                with self.assertRaises(TransportError):
                    self.transport.extend(TOPIC, ["r-1"], 30.0)

    def test_refused_request_is_a_transport_error_so_the_worker_falls_back(self) -> None:
        for status in (400, 413):
            with self.subTest(status=status):
                self.answer(status, {})
                with self.assertRaises(TransportError):
                    self.transport.extend(TOPIC, ["r-1"], 30.0)


if __name__ == "__main__":
    unittest.main()
