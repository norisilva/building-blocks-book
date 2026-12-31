"""HTTP transport adapter for distributor."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Any

from distributor.domain.errors import PermanentTransportError, TransportError

CONTENT_REJECTED_STATUSES = (400, 413)

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class HttpEventTransport:
    def __init__(self, base_url: str, subscription: str) -> None:
        self._topics = f"{base_url.rstrip('/')}/v1/topics"
        self._sub = subscription

    def subscribe(self, topic: str, max_deliveries: int, visibility_timeout_seconds: float) -> None:
        self._call(
            "PUT",
            self._sub_url(topic),
            {"max_deliveries": max_deliveries, "visibility_timeout_seconds": visibility_timeout_seconds},
            accepted=(200, 201),
        )

    def read(self, topic: str, max_messages: int, wait_seconds: float) -> list[dict[str, Any]]:
        body = self._call(
            "POST",
            self._sub_url(topic, "/reads"),
            {"max": max_messages, "wait_seconds": wait_seconds},
            timeout=wait_seconds + 10.0,
        )
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            raise TransportError("unexpected read payload")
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
    ) -> int:
        body = self._call(
            "POST",
            self._sub_url(topic, "/nacks"),
            {"receipts": receipts, "delay_seconds": delay_seconds, "permanent": permanent, "reason": reason[:200]},
        )
        return len((body or {}).get("nacked") or [])

    def publish(self, topic: str, event: dict[str, Any]) -> int | None:
        body = self._call(
            "POST",
            f"{self._topics}/{topic}/messages",
            event,
            accepted=(202,),
            content_type="application/cloudevents+json",
            content_rejected=CONTENT_REJECTED_STATUSES,
        )
        return (body or {}).get("subscriptions")

    def _sub_url(self, topic: str, suffix: str = "") -> str:
        return f"{self._topics}/{topic}/subscriptions/{self._sub}{suffix}"

    @staticmethod
    def _call(
        method: str,
        url: str,
        body: Any,
        accepted: tuple[int, ...] = (200,),
        content_type: str = "application/json",
        timeout: float = 10.0,
        content_rejected: tuple[int, ...] = (),
    ) -> Any:
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": content_type}, method=method)
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                status = resp.status
                raw = resp.read()
        except urllib.error.HTTPError as err:
            with err:
                if err.code in content_rejected:
                    raise PermanentTransportError(f"status {err.code}") from None
                raise TransportError(f"status {err.code}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise TransportError(str(exc)) from exc
        if status not in accepted:
            raise TransportError(f"status {status}")
        return json.loads(raw.decode("utf-8")) if raw else None
