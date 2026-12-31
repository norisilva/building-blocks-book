"""Optional AWS SQS/SNS outbound adapter consuming Terraform-provisioned queues and topics."""

from __future__ import annotations

import json
import math
from typing import Any

from ingestion.domain.errors import PermanentTransportError, TransportConfigurationError, TransportError

MAX_MESSAGE_BYTES = 262144
MAX_BATCH = 10
MAX_WAIT_SECONDS = 20
MAX_VISIBILITY_SECONDS = 43200
MAX_REASON_LEN = 200

CONFIGURATION_CODES = frozenset(
    {
        "AccessDenied",
        "AccessDeniedException",
        "AuthorizationError",
        "InvalidClientTokenId",
        "UnrecognizedClientException",
        "KMSAccessDenied",
        "KMS.AccessDeniedException",
        "NotFound",
        "ResourceNotFoundException",
        "QueueDoesNotExist",
        "AWS.SimpleQueueService.NonExistentQueue",
    }
)
CONTENT_REJECTED_CODES = frozenset(
    {"InvalidParameter", "InvalidParameterValue", "InvalidMessageContents", "MessageTooLong"}
)
EXPIRED_RECEIPT_CODES = frozenset({"ReceiptHandleIsInvalid", "InvalidParameterValue", "MessageNotInflight"})


def client_arguments(region: str, endpoint_url: str | None, local_emulator: bool) -> dict[str, Any]:
    """Arguments for the boto3 clients; static credentials only when the emulator flag is set."""
    arguments: dict[str, Any] = {"region_name": region}
    if endpoint_url:
        arguments["endpoint_url"] = endpoint_url
    if local_emulator:
        arguments["aws_access_key_id"] = "test"
        arguments["aws_secret_access_key"] = "test"
    return arguments


class AwsSqsSnsTransport:
    """Connects ingestion EventTransportPort directly to SQS queues and SNS topics."""

    def __init__(
        self,
        queue_urls: dict[str, str],
        dlq_urls: dict[str, str],
        topic_arns: dict[str, str],
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        local_emulator: bool = False,
        wait_seconds: float = 1.0,
        sqs_client: Any = None,
        sns_client: Any = None,
    ) -> None:
        self._queue_urls = queue_urls
        self._dlq_urls = dlq_urls
        self._topic_arns = topic_arns
        self._wait_seconds = min(max(math.ceil(wait_seconds), 1), MAX_WAIT_SECONDS)
        self._in_flight: dict[str, dict[str, str]] = {}
        if sqs_client is None or sns_client is None:
            sqs_client, sns_client = _build_clients(client_arguments(region, endpoint_url, local_emulator))
        self._sqs = sqs_client
        self._sns = sns_client

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        queue_url = self._mapped(self._queue_urls, topic, "queue_urls")
        self._mapped(self._dlq_urls, topic, "dlq_urls")
        try:
            self._sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])
        except Exception as exc:
            raise _classified(exc) from exc

    def read(self, topic: str, max_messages: int) -> list[dict[str, Any]]:
        queue_url = self._mapped(self._queue_urls, topic, "queue_urls")
        try:
            response = self._sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=min(max(max_messages, 1), MAX_BATCH),
                AttributeNames=["ApproximateReceiveCount"],
                WaitTimeSeconds=self._wait_seconds,
            )
        except Exception as exc:
            raise _classified(exc) from exc
        items = response.get("Messages", [])
        self._in_flight[topic] = {item["ReceiptHandle"]: item["Body"] for item in items}
        return [_to_message(item) for item in items]

    def ack(self, topic: str, receipt: str) -> bool:
        queue_url = self._mapped(self._queue_urls, topic, "queue_urls")
        try:
            self._sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt)
        except Exception as exc:
            if _error_code(exc) in EXPIRED_RECEIPT_CODES:
                return False
            raise _classified(exc) from exc
        self._in_flight.get(topic, {}).pop(receipt, None)
        return True

    def nack(
        self,
        topic: str,
        receipts: list[str],
        reason: str,
        delay_seconds: float = 0.0,
        permanent: bool = False,
    ) -> None:
        queue_url = self._mapped(self._queue_urls, topic, "queue_urls")
        for receipt in receipts:
            if permanent:
                self._dead_letter(topic, receipt, reason)
            else:
                self._set_visibility(queue_url, receipt, delay_seconds)

    def extend(self, topic: str, receipts: list[str], seconds: float) -> list[str]:
        queue_url = self._mapped(self._queue_urls, topic, "queue_urls")
        return [receipt for receipt in receipts if self._set_visibility(queue_url, receipt, seconds)]

    def publish(self, topic: str, event: dict[str, Any]) -> int | None:
        arn = self._mapped(self._topic_arns, topic, "topic_arns")
        message = json.dumps(event, ensure_ascii=False)
        if len(message.encode("utf-8")) > MAX_MESSAGE_BYTES:
            raise PermanentTransportError(f"message exceeds {MAX_MESSAGE_BYTES} bytes")
        try:
            self._sns.publish(TopicArn=arn, Message=message)
        except Exception as exc:
            if _error_code(exc) in CONTENT_REJECTED_CODES:
                raise PermanentTransportError(f"content rejected {_error_code(exc)}") from exc
            raise _classified(exc) from exc
        return None

    def _dead_letter(self, topic: str, receipt: str, reason: str) -> None:
        """Copies the unchanged body to the DLQ, then deletes it; an unknown receipt is left to the redrive policy."""
        dlq_url = self._mapped(self._dlq_urls, topic, "dlq_urls")
        body = self._in_flight.get(topic, {}).get(receipt)
        if body is None:
            return
        attributes = {"rejectionreason": {"DataType": "String", "StringValue": reason[:MAX_REASON_LEN]}}
        try:
            self._sqs.send_message(QueueUrl=dlq_url, MessageBody=body, MessageAttributes=attributes)
        except Exception as exc:
            raise _classified(exc) from exc
        self.ack(topic, receipt)

    def _set_visibility(self, queue_url: str, receipt: str, seconds: float) -> bool:
        """Makes the message visible again ``seconds`` from now; False when the receipt is no longer valid."""
        visibility = min(max(math.ceil(seconds), 0), MAX_VISIBILITY_SECONDS)
        try:
            self._sqs.change_message_visibility(QueueUrl=queue_url, ReceiptHandle=receipt, VisibilityTimeout=visibility)
        except Exception as exc:
            if _error_code(exc) in EXPIRED_RECEIPT_CODES:
                return False
            raise _classified(exc) from exc
        return True

    @staticmethod
    def _mapped(mapping: dict[str, str], topic: str, name: str) -> str:
        value = mapping.get(topic)
        if not value:
            raise TransportConfigurationError(f"missing transport.{name} entry for topic {topic}")
        return value


def _build_clients(arguments: dict[str, Any]) -> tuple[Any, Any]:
    try:
        import boto3
    except ImportError as exc:
        raise TransportConfigurationError("boto3 is required for aws_sqs_sns backend") from exc
    return boto3.client("sqs", **arguments), boto3.client("sns", **arguments)


def _to_message(item: dict[str, Any]) -> dict[str, Any]:
    """Maps one SQS item; ``event`` is None when the body is not a JSON object, so the worker rejects only it."""
    return {"receipt": item["ReceiptHandle"], "deliveries": _deliveries(item), "event": _parse_event(item["Body"])}


def _deliveries(item: dict[str, Any]) -> int:
    """An unreadable receive count is treated as the first delivery, so one item never fails the batch."""
    try:
        return int(item.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
    except (ValueError, TypeError):
        return 1


def _parse_event(body: str) -> dict[str, Any] | None:
    parsed = _parse_object(body)
    if parsed is not None and "TopicArn" in parsed and isinstance(parsed.get("Message"), str):
        return _parse_object(parsed["Message"])
    return parsed


def _parse_object(text: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    return str(error.get("Code", "")) if isinstance(error, dict) else ""


def _classified(exc: Exception) -> TransportError:
    code = _error_code(exc)
    detail = f"{type(exc).__name__} {code}".strip()
    if code in CONFIGURATION_CODES:
        return TransportConfigurationError(detail)
    return TransportError(detail)
