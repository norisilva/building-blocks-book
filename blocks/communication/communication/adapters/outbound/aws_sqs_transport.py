"""Optional AWS SQS/SNS outbound adapter for communication."""

from __future__ import annotations

import json
import math
from typing import Any

from communication.domain.errors import (
    PermanentTransportError,
    TransportConfigurationError,
    TransportError,
)

MAX_MESSAGE_BYTES = 262144
MAX_RECEIVE_BATCH = 10
MAX_WAIT_SECONDS = 20
MAX_VISIBILITY_SECONDS = 43200
MAX_REASON_CHARS = 256
DEFAULT_REASON = "rejected"

_EXPIRED_RECEIPT_CODES = frozenset({"ReceiptHandleIsInvalid", "InvalidParameterValue", "MessageNotInflight"})
_CONTENT_CODES = frozenset({"InvalidParameter", "InvalidParameterValue", "InvalidMessageContents", "MessageTooLong"})
_CONFIGURATION_CODES = frozenset(
    {
        "AccessDenied",
        "AccessDeniedException",
        "AuthorizationError",
        "InvalidClientTokenId",
        "UnrecognizedClientException",
        "NotFound",
        "ResourceNotFoundException",
        "QueueDoesNotExist",
        "AWS.SimpleQueueService.NonExistentQueue",
        "InvalidParameter",
        "InvalidParameterValue",
        "ValidationError",
        "ValidationException",
        "KMSAccessDenied",
        "KMSNotFound",
        "KMSDisabled",
    }
)


def client_arguments(region: str, endpoint_url: str | None, local_emulator: bool) -> dict[str, Any]:
    """Arguments for boto3.client. Placeholder credentials only when the emulator flag is on."""
    arguments: dict[str, Any] = {"region_name": region}
    if endpoint_url:
        arguments["endpoint_url"] = endpoint_url
    if local_emulator:
        arguments["aws_access_key_id"] = "test"
        arguments["aws_secret_access_key"] = "test"
    return arguments


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    return str(error.get("Code", "")) if isinstance(error, dict) else ""


def _translate(exc: Exception, carries_content: bool = False) -> Exception:
    """Map a client failure to the typed port errors. Unknown failures stay transient."""
    code = _error_code(exc)
    detail = code or type(exc).__name__
    if carries_content and code in _CONTENT_CODES:
        return PermanentTransportError(detail)
    if code in _CONFIGURATION_CODES:
        return TransportConfigurationError(detail)
    return TransportError(detail)


def _parse_event(raw_body: str) -> dict[str, Any] | None:
    """Return the event carried by an SQS body, or None when it is not a JSON object."""
    try:
        body = json.loads(raw_body)
        if isinstance(body, dict) and "Message" in body and "TopicArn" in body:
            body = json.loads(body["Message"])
    except (ValueError, TypeError, RecursionError):
        return None
    return body if isinstance(body, dict) else None


def _deliveries(item: dict[str, Any]) -> int:
    try:
        return int(item.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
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
    ) -> None:
        self._queue_urls = queue_urls
        self._dlq_urls = dlq_urls
        self._topic_arns = topic_arns
        self._in_flight: dict[str, dict[str, str]] = {}
        if sqs_client is not None and sns_client is not None:
            self._sqs, self._sns = sqs_client, sns_client
            return
        try:
            import boto3
        except ImportError as exc:
            raise TransportConfigurationError("boto3 is required for aws_sqs_sns backend") from exc
        arguments = client_arguments(region, endpoint_url, local_emulator)
        self._sqs = boto3.client("sqs", **arguments)
        self._sns = boto3.client("sns", **arguments)

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        """The queue and its redrive policy are provisioned outside: only check the queue is reachable."""
        queue_url = self._queue_url(topic)
        try:
            self._sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])
        except Exception as exc:
            raise _translate(exc) from exc

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict[str, Any]]:
        """Bodies that are not a JSON object come back with event None so the caller rejects them one by one."""
        queue_url = self._queue_url(topic)
        try:
            response = self._sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=min(max(int(max_messages), 1), MAX_RECEIVE_BATCH),
                AttributeNames=["ApproximateReceiveCount"],
                WaitTimeSeconds=min(max(math.ceil(wait_seconds), 0), MAX_WAIT_SECONDS),
            )
        except Exception as exc:
            raise _translate(exc) from exc
        items = response.get("Messages", [])
        self._in_flight[topic] = {item["ReceiptHandle"]: item["Body"] for item in items}
        return [
            {"receipt": item["ReceiptHandle"], "deliveries": _deliveries(item), "event": _parse_event(item["Body"])}
            for item in items
        ]

    def ack(self, topic: str, receipt: str) -> bool:
        self._in_flight.get(topic, {}).pop(receipt, None)
        return self._delete(self._queue_url(topic), receipt)

    def nack(
        self,
        topic: str,
        receipts: list[str],
        reason: str,
        delay_seconds: float = 0.0,
        permanent: bool = False,
    ) -> int:
        if permanent:
            return sum(self._dead_letter(topic, receipt, reason) for receipt in receipts)
        visibility = min(max(math.ceil(delay_seconds), 0), MAX_VISIBILITY_SECONDS)
        return sum(self._postpone(topic, receipt, visibility) for receipt in receipts)

    def publish(self, topic: str, event: dict[str, Any]) -> int | None:
        """SNS does not report how many subscriptions received the message: return None."""
        arn = self._topic_arns.get(topic)
        if not arn:
            raise TransportConfigurationError(f"missing topic_arn for {topic}")
        message = json.dumps(event, ensure_ascii=False, allow_nan=False)
        size = len(message.encode("utf-8"))
        if size > MAX_MESSAGE_BYTES:
            raise PermanentTransportError(f"message of {size} bytes exceeds {MAX_MESSAGE_BYTES}")
        try:
            self._sns.publish(TopicArn=arn, Message=message)
        except Exception as exc:
            raise _translate(exc, carries_content=True) from exc
        return None

    def _queue_url(self, topic: str) -> str:
        queue_url = self._queue_urls.get(topic)
        if not queue_url:
            raise TransportConfigurationError(f"missing queue_url for {topic}")
        return queue_url

    def _delete(self, queue_url: str, receipt: str) -> bool:
        try:
            self._sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt)
        except Exception as exc:
            if _error_code(exc) in _EXPIRED_RECEIPT_CODES:
                return False
            raise _translate(exc) from exc
        return True

    def _dead_letter(self, topic: str, receipt: str, reason: str) -> bool:
        """Copy the original body to the DLQ, then delete it. An unknown receipt is left to the redrive policy."""
        dlq_url = self._dlq_urls.get(topic)
        if not dlq_url:
            raise TransportConfigurationError(f"missing dlq_url for {topic}")
        body = self._in_flight.get(topic, {}).get(receipt)
        if body is None:
            return False
        attributes = {
            "rejectionreason": {"DataType": "String", "StringValue": reason[:MAX_REASON_CHARS] or DEFAULT_REASON}
        }
        try:
            self._sqs.send_message(QueueUrl=dlq_url, MessageBody=body, MessageAttributes=attributes)
        except Exception as exc:
            raise _translate(exc) from exc
        del self._in_flight[topic][receipt]
        return self._delete(self._queue_url(topic), receipt)

    def _postpone(self, topic: str, receipt: str, visibility: int) -> bool:
        self._in_flight.get(topic, {}).pop(receipt, None)
        try:
            self._sqs.change_message_visibility(
                QueueUrl=self._queue_url(topic), ReceiptHandle=receipt, VisibilityTimeout=visibility
            )
        except Exception as exc:
            if _error_code(exc) in _EXPIRED_RECEIPT_CODES:
                return False
            raise _translate(exc) from exc
        return True
