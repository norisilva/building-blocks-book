"""Optional AWS SQS/SNS outbound adapter for distributor."""

from __future__ import annotations

import json
import math
from collections import OrderedDict
from typing import Any, Callable

from distributor.domain.errors import PermanentTransportError, TransportConfigurationError, TransportError
from distributor.domain.projection import MAX_EVENT_BYTES

SQS_MAX_BATCH = 10
SQS_MAX_WAIT_SECONDS = 20
SQS_MAX_VISIBILITY_SECONDS = 43200
MAX_REASON_CHARS = 256
MAX_TRACKED_BODIES = 10000
EMULATOR_CREDENTIAL = "test"

EXPIRED_RECEIPT_CODES = frozenset(
    {
        "ReceiptHandleIsInvalid",
        "InvalidParameterValue",
        "MessageNotInflight",
        "AWS.SimpleQueueService.MessageNotInflight",
    }
)
CONTENT_REJECTED_CODES = frozenset(
    {"InvalidParameter", "InvalidParameterValue", "InvalidMessageContents", "MessageTooLong"}
)
CONFIGURATION_CODES = frozenset(
    {
        "AccessDenied",
        "AccessDeniedException",
        "AuthorizationError",
        "AuthorizationErrorException",
        "InvalidClientTokenId",
        "UnrecognizedClientException",
        "InvalidSignatureException",
        "SignatureDoesNotMatch",
        "ExpiredToken",
        "ExpiredTokenException",
        "NotFound",
        "NotFoundException",
        "ResourceNotFoundException",
        "QueueDoesNotExist",
        "AWS.SimpleQueueService.NonExistentQueue",
        "ValidationError",
        "ValidationException",
        "InvalidAddress",
        "KMSAccessDenied",
        "KMSAccessDeniedException",
        "KMSDisabled",
        "KMSNotFound",
        "KMS.AccessDeniedException",
        "KMS.DisabledException",
        "KMS.NotFoundException",
    }
)

RejectionListener = Callable[[str, str], None]


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    code = error.get("Code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else ""


def _translate(exc: Exception, operation: str) -> TransportError:
    code = _error_code(exc)
    detail = f"{operation} failed {code or type(exc).__name__}"
    if code in CONFIGURATION_CODES:
        return TransportConfigurationError(detail)
    return TransportError(detail)


def _decode_event(body: str) -> dict[str, Any]:
    """Returns the CloudEvent of an SQS body, unwrapping the SNS notification envelope when present."""
    parsed = json.loads(body)
    if isinstance(parsed, dict) and "Message" in parsed and "TopicArn" in parsed:
        parsed = json.loads(parsed["Message"])
    if not isinstance(parsed, dict):
        raise ValueError("event is not a JSON object")
    return parsed


def _deliveries(item: dict[str, Any]) -> int:
    """Returns the receive count of an SQS message, or 1 when the attribute is absent or unreadable."""
    attributes = item.get("Attributes")
    raw = attributes.get("ApproximateReceiveCount", "1") if isinstance(attributes, dict) else "1"
    try:
        return int(raw)
    except (ValueError, TypeError):
        return 1


class AwsSqsSnsTransport:
    def __init__(
        self,
        queue_urls: dict[str, str],
        dlq_urls: dict[str, str],
        topic_arns: dict[str, str],
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        local_emulator: bool = False,
        sqs_client: Any = None,
        sns_client: Any = None,
        on_rejected: RejectionListener | None = None,
    ) -> None:
        self._queue_urls = queue_urls
        self._dlq_urls = dlq_urls
        self._topic_arns = topic_arns
        self._on_rejected = on_rejected
        self._bodies: OrderedDict[str, str] = OrderedDict()
        if sqs_client is None or sns_client is None:
            sqs_client, sns_client = self._build_clients(region, endpoint_url, local_emulator)
        self._sqs, self._sns = sqs_client, sns_client

    @staticmethod
    def _build_clients(region: str, endpoint_url: str | None, local_emulator: bool) -> tuple[Any, Any]:
        try:
            import boto3
        except ImportError as exc:
            raise TransportConfigurationError("boto3 is required for aws_sqs_sns backend") from exc
        kwargs: dict[str, Any] = {"region_name": region}
        if endpoint_url:
            kwargs["endpoint_url"] = endpoint_url
        if local_emulator:
            kwargs["aws_access_key_id"] = EMULATOR_CREDENTIAL
            kwargs["aws_secret_access_key"] = EMULATOR_CREDENTIAL
        return boto3.client("sqs", **kwargs), boto3.client("sns", **kwargs)

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        """Checks that the pre-provisioned source queue and its DLQ are reachable; Terraform owns their settings."""
        for url in (self._queue_url(topic), self._dlq_url(topic)):
            try:
                self._sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])
            except Exception as exc:
                raise _translate(exc, "get_queue_attributes") from exc

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict[str, Any]]:
        queue_url = self._queue_url(topic)
        try:
            response = self._sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=min(max(int(max_messages), 1), SQS_MAX_BATCH),
                AttributeNames=["ApproximateReceiveCount"],
                WaitTimeSeconds=min(max(math.ceil(wait_seconds), 0), SQS_MAX_WAIT_SECONDS),
            )
        except Exception as exc:
            raise _translate(exc, "receive_message") from exc
        batch: list[dict[str, Any]] = []
        for item in response.get("Messages", []):
            message = self._to_message(topic, item)
            if message is not None:
                batch.append(message)
        return batch

    def _to_message(self, topic: str, item: dict[str, Any]) -> dict[str, Any] | None:
        """Converts one SQS message; an undecodable body is dead-lettered on the spot and yields None."""
        receipt, body = item["ReceiptHandle"], item["Body"]
        self._remember(receipt, body)
        try:
            event = _decode_event(body)
        except (ValueError, TypeError, RecursionError):
            reason = "invalid message body"
            self._dead_letter(topic, receipt, reason)
            if self._on_rejected is not None:
                self._on_rejected(topic, reason)
            return None
        return {"receipt": receipt, "deliveries": _deliveries(item), "event": event}

    def ack(self, topic: str, receipt: str) -> bool:
        queue_url = self._queue_url(topic)
        self._bodies.pop(receipt, None)
        return self._delete(queue_url, receipt)

    def nack(
        self,
        topic: str,
        receipts: list[str],
        reason: str,
        delay_seconds: float = 0.0,
        permanent: bool = False,
    ) -> int:
        queue_url = self._queue_url(topic)
        if permanent:
            return sum(self._dead_letter(topic, receipt, reason) for receipt in receipts)
        timeout = min(max(math.ceil(delay_seconds), 0), SQS_MAX_VISIBILITY_SECONDS)
        return sum(self._delay(queue_url, receipt, timeout) for receipt in receipts)

    def publish(self, topic: str, event: dict[str, Any]) -> int | None:
        arn = self._topic_arns.get(topic)
        if not arn:
            raise TransportConfigurationError(f"missing topic_arn for {topic}")
        try:
            message = json.dumps(event, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise PermanentTransportError("event is not serializable") from exc
        if len(message.encode("utf-8")) > MAX_EVENT_BYTES:
            raise PermanentTransportError(f"event exceeds {MAX_EVENT_BYTES} bytes")
        try:
            self._sns.publish(TopicArn=arn, Message=message)
        except Exception as exc:
            if _error_code(exc) in CONTENT_REJECTED_CODES:
                raise PermanentTransportError(f"publish rejected {_error_code(exc)}") from exc
            raise _translate(exc, "publish") from exc
        return None

    def _dead_letter(self, topic: str, receipt: str, reason: str) -> int:
        """Copies the original body to the DLQ and only then deletes it from the source queue.

        A receipt whose body is not tracked is left alone, so the queue redrive policy decides its fate.
        """
        queue_url, dlq_url = self._queue_url(topic), self._dlq_url(topic)
        body = self._bodies.get(receipt)
        if body is None:
            return 0
        attributes = {"rejectionreason": {"DataType": "String", "StringValue": reason[:MAX_REASON_CHARS] or "rejected"}}
        try:
            self._sqs.send_message(QueueUrl=dlq_url, MessageBody=body, MessageAttributes=attributes)
        except Exception as exc:
            raise _translate(exc, "send_message") from exc
        self._bodies.pop(receipt, None)
        self._delete(queue_url, receipt)
        return 1

    def _delete(self, queue_url: str, receipt: str) -> bool:
        try:
            self._sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt)
        except Exception as exc:
            if _error_code(exc) in EXPIRED_RECEIPT_CODES:
                return False
            raise _translate(exc, "delete_message") from exc
        return True

    def _delay(self, queue_url: str, receipt: str, timeout: int) -> int:
        try:
            self._sqs.change_message_visibility(QueueUrl=queue_url, ReceiptHandle=receipt, VisibilityTimeout=timeout)
        except Exception as exc:
            if _error_code(exc) in EXPIRED_RECEIPT_CODES:
                return 0
            raise _translate(exc, "change_message_visibility") from exc
        return 1

    def _remember(self, receipt: str, body: str) -> None:
        self._bodies[receipt] = body
        while len(self._bodies) > MAX_TRACKED_BODIES:
            self._bodies.popitem(last=False)

    def _queue_url(self, topic: str) -> str:
        return self._configured(self._queue_urls, topic, "queue_url")

    def _dlq_url(self, topic: str) -> str:
        return self._configured(self._dlq_urls, topic, "dlq_url")

    @staticmethod
    def _configured(urls: dict[str, str], topic: str, kind: str) -> str:
        url = urls.get(topic)
        if not url:
            raise TransportConfigurationError(f"missing {kind} for {topic}")
        return url
