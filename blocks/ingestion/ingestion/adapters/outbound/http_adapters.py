"""Outbound HTTP adapters for transport, destination product, and idempotency block."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from ingestion.adapters.outbound.http_client import HttpCallError, request_json
from ingestion.domain.errors import (
    DestinationRejectedError,
    DestinationUnavailableError,
    IdempotencyRejectedError,
    IdempotencyUnavailableError,
    PermanentTransportError,
    SubscriptionMissingError,
    TransportError,
)
from ingestion.ports.outbound import LeaseState, LeaseTicket

TRANSPORT_TIMEOUT = 5.0
CONTENT_REJECTED_STATUSES = (400, 413)
MAX_REASON_LEN = 200


class HttpEventTransport:
    def __init__(self, base_url: str, subscription: str) -> None:
        self._topics_url = f"{base_url.rstrip('/')}/v1/topics"
        self._subscription = subscription

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        self._call(
            "PUT",
            self._sub_url(topic),
            {"max_deliveries": max_deliveries, "visibility_timeout_seconds": visibility_timeout_seconds},
            accepted=(200, 201),
        )

    def read(self, topic: str, max_messages: int) -> list[dict[str, Any]]:
        body = self._call("POST", self._sub_url(topic, "/reads"), {"max": max_messages, "wait_seconds": 0})
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            raise TransportError("unexpected read response body")
        return body["messages"]

    def ack(self, topic: str, receipt: str) -> bool:
        body = self._call("POST", self._sub_url(topic, "/acks"), {"receipts": [receipt]})
        return receipt not in ((body or {}).get("unknown") or [])

    def nack(
        self,
        topic: str,
        receipts: list[str],
        reason: str,
        delay_seconds: float = 0.0,
        permanent: bool = False,
    ) -> None:
        self._call(
            "POST",
            self._sub_url(topic, "/nacks"),
            {
                "receipts": receipts,
                "delay_seconds": delay_seconds,
                "permanent": permanent,
                "reason": reason[:MAX_REASON_LEN],
            },
        )

    def extend(self, topic: str, receipts: list[str], seconds: float) -> list[str]:
        payload = {"receipts": receipts, "visibility_timeout_seconds": seconds}
        try:
            body = self._call("POST", self._sub_url(topic, "/extensions"), payload)
        except PermanentTransportError as exc:
            raise TransportError(f"extension refused {exc}") from exc
        if not isinstance(body, dict) or not isinstance(body.get("extended"), list):
            raise TransportError("unexpected extension response body")
        return [receipt for receipt in receipts if receipt in body["extended"]]

    def publish(self, topic: str, event: dict[str, Any]) -> int | None:
        body = self._call(
            "POST",
            f"{self._topics_url}/{topic}/messages",
            event,
            accepted=(202,),
            content_type="application/cloudevents+json",
        )
        return (body or {}).get("subscriptions")

    def _sub_url(self, topic: str, suffix: str = "") -> str:
        return f"{self._topics_url}/{topic}/subscriptions/{self._subscription}{suffix}"

    @staticmethod
    def _call(
        method: str,
        url: str,
        body: Any,
        accepted: tuple[int, ...] = (200,),
        content_type: str = "application/json",
    ) -> Any:
        try:
            status, payload, _ = request_json(method, url, TRANSPORT_TIMEOUT, body, content_type)
        except HttpCallError as exc:
            raise TransportError(f"no response {exc}") from exc
        if status == 404:
            raise SubscriptionMissingError("subscription not found")
        if status in CONTENT_REJECTED_STATUSES:
            raise PermanentTransportError(f"content rejected with status {status}")
        if status not in accepted:
            raise TransportError(f"unexpected status {status}")
        return payload


class HttpDestinationClient:
    def __init__(self, url: str, health_url: str, timeout_seconds: float, headers: dict[str, str] | None = None) -> None:
        self._url = url
        self._health_url = health_url
        self._timeout = timeout_seconds
        self._headers = headers or {}

    def deliver(self, event: dict[str, Any]) -> dict[str, Any] | None:
        try:
            status, body, _ = request_json(
                "POST",
                self._url,
                self._timeout,
                event,
                content_type="application/cloudevents+json",
                extra_headers=self._headers,
            )
        except HttpCallError as exc:
            raise DestinationUnavailableError(str(exc)) from exc
        if status == 204:
            return None
        if status == 422:
            raise DestinationRejectedError("destination rejected event")
        if status != 200 or not isinstance(body, dict):
            raise DestinationUnavailableError(f"status {status}")
        try:
            json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, RecursionError) as exc:
            raise DestinationUnavailableError("non-serializable response") from exc
        return body

    def check_health(self) -> bool:
        try:
            status, _, _ = request_json("GET", self._health_url, self._timeout)
            return status == 200
        except HttpCallError:
            return False


class HttpIdempotencyClient:
    def __init__(
        self,
        base_url: str,
        lease_seconds: float,
        retention_seconds: float,
        timeout_seconds: float,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._payload = {"lease_seconds": lease_seconds, "retention_seconds": retention_seconds}
        self._timeout = timeout_seconds

    def reserve(self, key: str) -> LeaseTicket:
        status, body, headers = self._call("PUT", f"/v1/keys/{quote(key, safe=':._-')}", self._payload)
        if status == 201 and isinstance(body, dict) and isinstance(body.get("owner"), str):
            return LeaseTicket(LeaseState.CREATED, owner=body["owner"])
        if status == 200:
            return LeaseTicket(LeaseState.COMPLETED)
        if status == 409:
            retry_after = _parse_retry_after(headers.get("Retry-After"))
            return LeaseTicket(LeaseState.IN_PROGRESS, retry_after_seconds=retry_after)
        raise _map_status(status)

    def complete(self, key: str, owner: str) -> None:
        status, _, _ = self._call("POST", f"/v1/keys/{quote(key, safe=':._-')}/completion", {"owner": owner})
        if status != 204:
            raise _map_status(status)

    def release(self, key: str, owner: str) -> None:
        status, _, _ = self._call("DELETE", f"/v1/keys/{quote(key, safe=':._-')}?owner={quote(owner, safe='')}")
        if status != 204:
            raise _map_status(status)

    def check_health(self) -> bool:
        try:
            status, _, _ = request_json("GET", f"{self._base}/health", self._timeout)
            return status == 200
        except HttpCallError:
            return False

    def _call(self, method: str, path: str, body: Any = None):
        try:
            return request_json(method, self._base + path, self._timeout, body)
        except HttpCallError as exc:
            raise IdempotencyUnavailableError(str(exc)) from exc


def _map_status(status: int) -> Exception:
    if status >= 500:
        return IdempotencyUnavailableError(f"status {status}")
    return IdempotencyRejectedError(f"status {status}")


def _parse_retry_after(raw: str | None) -> int:
    try:
        return min(max(int(raw or 1), 1), 3600)
    except ValueError:
        return 1
