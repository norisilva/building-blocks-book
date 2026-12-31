"""HTTP server implementing the English Event Transport Contract v2."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlsplit

from local_transport import VERSION
from local_transport.cloudevents import InvalidEventError, validate_event
from local_transport.store import (
    DlqMessageNotFoundError,
    LocalTransportStore,
    StorageUnavailableError,
    SubscriptionNotFoundError,
    utc_now_iso,
)

MAX_BODY_BYTES = 262_144
BODY_CHUNK_BYTES = 65_536
DISCARD_IDLE_SECONDS = 0.5  # a refused body stops being drained once the sender goes quiet this long
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
PLAIN_INTEGER = re.compile(r"[0-9]{1,18}", re.ASCII)  # 18 digits fit a signed 64-bit integer
SUBSCRIPTION_FIELDS = frozenset({"max_deliveries", "visibility_timeout_seconds"})
EXTRA_METHODS = ("DELETE", "HEAD", "OPTIONS", "PATCH")

Routes = dict[str, Callable[[], None]]


def parse_plain_integer(raw: str) -> int | None:
    """Value of a short run of ASCII digits; None for anything else, so the caller names the problem."""
    return int(raw) if PLAIN_INTEGER.fullmatch(raw) else None


def log_json(level: str, message: str, **fields: Any) -> None:
    record = {
        "timestamp": utc_now_iso(),
        "level": level,
        "block": "local-transport",
        "message": message,
        **fields,
    }
    sys.stderr.write(json.dumps(record) + "\n")
    sys.stderr.flush()


class ProblemError(Exception):
    def __init__(
        self, status: int, code: str, title: str, detail: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(detail)
        self.headers = headers or {}
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail


class TransportServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], store: LocalTransportStore) -> None:
        self.store = store
        super().__init__(address, TransportRequestHandler)

    def handle_error(self, request, client_address) -> None:
        log_json("error", "request handling failed", error_type=type(sys.exc_info()[1]).__name__)


class TransportRequestHandler(BaseHTTPRequestHandler):
    server: TransportServer
    timeout = 30
    body_deadline_seconds = 10  # total, for a body that arrives in drops
    refused_body_bytes = 0  # announced size of a body refused by its Content-Length alone

    def do_GET(self) -> None:
        self._dispatch()

    do_POST = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = do_PATCH = do_GET

    def _dispatch(self) -> None:
        try:
            parsed = urlsplit(self.path)
            parts = [unquote(p) for p in parsed.path.strip("/").split("/") if p]
            routes = self._routes(parts, parse_qs(parsed.query))
            if routes is None:
                raise ProblemError(404, "not-found", "Route not found", "Requested route does not exist.")
            handler = routes.get(self.command)
            if handler is None:
                raise ProblemError(
                    405,
                    "method-not-allowed",
                    "Method not allowed",
                    "Method is not supported by this route.",
                    headers={"Allow": ", ".join(sorted(routes))},
                )
            handler()
        except ProblemError as err:
            self._send_problem(err)
        except SubscriptionNotFoundError as err:
            self._send_problem(ProblemError(404, "not-found", "Subscription not found", str(err)))
        except DlqMessageNotFoundError as err:
            self._send_problem(ProblemError(404, "not-found", "DLQ message not found", str(err)))
        except StorageUnavailableError:
            self._send_problem(ProblemError(503, "storage-unavailable", "Storage unavailable", "Transport storage failed."))
        except Exception as exc:
            log_json("error", "unhandled transport error", error_type=type(exc).__name__)
            self._send_problem(ProblemError(500, "internal-error", "Internal error", "Unexpected transport failure."))
        if self.refused_body_bytes:
            self._discard_body(self.refused_body_bytes)

    def _routes(self, parts: list[str], query: dict[str, list[str]]) -> Routes | None:
        """Maps the path to its handlers by method; None when the path is not a route."""
        if parts == ["health"]:
            return {"GET": self._handle_health}
        if parts == ["v1", "topics"]:
            return {"GET": self._handle_topics}
        if len(parts) < 4 or parts[:2] != ["v1", "topics"]:
            return None
        topic, rest = parts[2], parts[3:]
        if rest == ["messages"]:
            return {"POST": lambda: self._handle_publish(topic)}
        if rest[0] != "subscriptions" or len(rest) < 2:
            return None
        return self._subscription_routes(topic, rest[1], rest[2:], query)

    def _subscription_routes(
        self, topic: str, sub: str, tail: list[str], query: dict[str, list[str]]
    ) -> Routes | None:
        if not tail:
            return {"PUT": lambda: self._handle_subscribe(topic, sub)}
        if tail == ["reads"]:
            return {"POST": lambda: self._handle_read(topic, sub)}
        if tail == ["acks"]:
            return {"POST": lambda: self._handle_ack(topic, sub)}
        if tail == ["nacks"]:
            return {"POST": lambda: self._handle_nack(topic, sub)}
        if tail == ["extensions"]:
            return {"POST": lambda: self._handle_extension(topic, sub)}
        if tail == ["dlq"]:
            return {"GET": lambda: self._handle_list_dlq(topic, sub, query)}
        if len(tail) == 3 and tail[0] == "dlq" and tail[2] == "requeue":
            return {"POST": lambda: self._handle_requeue(topic, sub, tail[1])}
        return None

    def _handle_health(self) -> None:
        try:
            diag = self.server.store.diagnostics()
        except StorageUnavailableError:
            return self._send_json(503, self._health_body("unavailable"))
        body = self._health_body("ok")
        body["counters"] = {"published": diag["published"], "dead": diag["dead"]}
        body["subscriptions"] = diag["subscriptions"]
        self._send_json(200, body)

    @staticmethod
    def _health_body(storage: str) -> dict[str, Any]:
        return {
            "block": "local-transport",
            "version": VERSION,
            "status": storage,
            "ready": storage == "ok",
            "dependencies": {"storage": storage},
        }

    def _handle_topics(self) -> None:
        diag = self.server.store.diagnostics()
        self._send_json(200, {"topics": diag["topics"]})

    def _handle_publish(self, topic: str) -> None:
        self._validate_name(topic, "topic")
        event = self._read_json_body()
        try:
            validate_event(event)
        except InvalidEventError as err:
            raise ProblemError(400, "invalid-event", "Invalid CloudEvent", str(err)) from None
        result = self.server.store.publish(topic, event)
        self._send_json(202, result)

    def _handle_subscribe(self, topic: str, subscription: str) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        body = self._read_optional_object("Subscription")
        unknown = sorted(set(body) - SUBSCRIPTION_FIELDS)
        if unknown:
            raise ProblemError(
                422, "invalid-parameter", "Invalid parameter", f"Unknown field {unknown[0][:40]!a}."
            )
        max_deliveries = body.get("max_deliveries", 5)
        visibility = body.get("visibility_timeout_seconds", 30)
        if isinstance(max_deliveries, bool) or not isinstance(max_deliveries, int) or not 1 <= max_deliveries <= 100:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "max_deliveries must be int 1..100.")
        if isinstance(visibility, bool) or not isinstance(visibility, (int, float)) or not 0.1 <= visibility <= 3600:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "visibility_timeout_seconds must be 0.1..3600.")
        created, payload = self.server.store.subscribe(topic, subscription, max_deliveries, float(visibility))
        self._send_json(201 if created else 200, payload)

    def _handle_read(self, topic: str, subscription: str) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        body = self._read_optional_object("Read")
        max_msgs = body.get("max", 10)
        wait_secs = body.get("wait_seconds", 0)
        if isinstance(max_msgs, bool) or not isinstance(max_msgs, int) or not 1 <= max_msgs <= 100:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "max must be int 1..100.")
        if isinstance(wait_secs, bool) or not isinstance(wait_secs, (int, float)) or not 0 <= wait_secs <= 20:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "wait_seconds must be 0..20.")
        messages = self.server.store.read(topic, subscription, max_msgs, float(wait_secs))
        self._send_json(200, {"messages": messages})

    def _handle_ack(self, topic: str, subscription: str) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        receipts = self._read_object("Ack").get("receipts")
        if not isinstance(receipts, list) or not all(isinstance(r, str) for r in receipts):
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "receipts must be a list of strings.")
        once_each = list(dict.fromkeys(receipts))  # a repeated receipt is confirmed once, not also unknown
        self._send_json(200, self.server.store.ack(topic, subscription, once_each))

    def _handle_nack(self, topic: str, subscription: str) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        body = self._read_object("Nack")
        receipts = body.get("receipts")
        if not isinstance(receipts, list) or not all(isinstance(r, str) for r in receipts):
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "receipts must be a list of strings.")
        delay = body.get("delay_seconds", 0)
        permanent = body.get("permanent", False)
        reason = body.get("reason", "")
        if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not 0 <= delay <= 3600:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "delay_seconds must be 0..3600.")
        if not isinstance(permanent, bool):
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "permanent must be boolean.")
        if not isinstance(reason, str):
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "reason must be string.")
        result = self.server.store.nack(topic, subscription, receipts, float(delay), permanent, reason)
        self._send_json(200, result)

    def _handle_extension(self, topic: str, subscription: str) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        body = self._read_object("Extension")
        receipts = body.get("receipts")
        if not isinstance(receipts, list) or not all(isinstance(r, str) for r in receipts):
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "receipts must be a list of strings.")
        timeout = body.get("visibility_timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 3600:
            raise ProblemError(
                422, "invalid-parameter", "Invalid parameter", "visibility_timeout_seconds must be above 0, up to 3600."
            )
        once_each = list(dict.fromkeys(receipts))  # a repeated receipt is extended once
        self._send_json(200, self.server.store.extend(topic, subscription, once_each, float(timeout)))

    def _handle_list_dlq(self, topic: str, subscription: str, query: dict[str, list[str]]) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        maximum = parse_plain_integer(query.get("max", ["50"])[0])
        if maximum is None or not 1 <= maximum <= 500:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "max must be 1..500.")
        dead = self.server.store.list_dlq(topic, subscription, maximum)
        self._send_json(200, {"dead_letters": dead})

    def _handle_requeue(self, topic: str, subscription: str, raw_position: str) -> None:
        self._validate_name(topic, "topic")
        self._validate_name(subscription, "subscription")
        position = parse_plain_integer(raw_position)
        if position is None:
            raise ProblemError(422, "invalid-parameter", "Invalid parameter", "position must be integer.")
        self.server.store.requeue_dlq(topic, subscription, position)
        self._send_json(204, None)

    def _validate_name(self, value: str, label: str) -> None:
        if not NAME_PATTERN.fullmatch(value):
            raise ProblemError(400, "invalid-name", "Invalid identifier", f"{label} has invalid format.")

    def _read_optional_object(self, label: str) -> dict[str, Any]:
        """An empty body means defaults; any JSON value that is not an object, null included, is refused."""
        return {} if self._announced_body_length() == 0 else self._read_object(label)

    def _read_object(self, label: str) -> dict[str, Any]:
        body = self._read_json_body()
        if not isinstance(body, dict):
            raise ProblemError(400, "malformed-body", "Malformed body", f"{label} payload must be a JSON object.")
        return body

    def _announced_body_length(self) -> int:
        length = parse_plain_integer(self.headers.get("Content-Length", "0"))
        if "Transfer-Encoding" in self.headers or length is None:
            raise ProblemError(400, "malformed-body", "Malformed body", "Valid Content-Length header is required.")
        return length

    def _read_json_body(self) -> Any:
        length = self._announced_body_length()
        if length > MAX_BODY_BYTES:
            # The header alone settles it: answer now, drain what was already sent afterwards.
            self.close_connection = True
            self.refused_body_bytes = length
            raise ProblemError(413, "payload-too-large", "Payload too large", "Body exceeds 256 KiB limit.")
        if length == 0:
            raise ProblemError(400, "malformed-body", "Malformed body", "Request body is required.")
        raw = b"".join(self._receive_body(length))
        if len(raw) < length:
            self.close_connection = True
            raise ProblemError(
                400, "malformed-body", "Malformed body", "Request body did not arrive complete in time."
            )
        try:
            parsed = json.loads(raw.decode("utf-8"))
            json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
            return parsed
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise ProblemError(400, "malformed-body", "Malformed body", "Body is not valid UTF-8 JSON.") from None

    def _receive_body(self, length: int):
        """Yields the body in chunks; stops early when the sender ends or the total deadline expires."""
        deadline = time.monotonic() + self.body_deadline_seconds
        try:
            while length > 0 and (remaining := deadline - time.monotonic()) > 0:
                self.connection.settimeout(remaining)
                chunk = self.rfile.read1(min(length, BODY_CHUNK_BYTES))
                if not chunk:
                    return
                length -= len(chunk)
                yield chunk
        except TimeoutError:
            return
        finally:
            self.connection.settimeout(self.timeout)

    def _discard_body(self, length: int) -> None:
        """Consumes a refused body after the 413 went out; otherwise the sender may see a reset instead."""
        deadline = time.monotonic() + self.body_deadline_seconds
        pending = min(length, MAX_BODY_BYTES * 2)
        try:
            while pending > 0 and (remaining := deadline - time.monotonic()) > 0:
                self.connection.settimeout(min(remaining, DISCARD_IDLE_SECONDS))
                chunk = self.rfile.read1(min(pending, BODY_CHUNK_BYTES))
                if not chunk:
                    return
                pending -= len(chunk)
        except OSError:  # idle timeout or a sender that hung up
            return

    def _send_problem(self, err: ProblemError) -> None:
        self._send_json(
            err.status,
            {
                "type": f"urn:tool:local-transport:error:{err.code}",
                "title": err.title,
                "status": err.status,
                "detail": err.detail,
            },
            content_type="application/problem+json",
            headers=err.headers,
        )

    def _send_json(
        self,
        status: int,
        body: Any,
        content_type: str = "application/json",
        headers: dict[str, str] | None = None,
    ) -> None:
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if status != 204 and self.command != "HEAD":
            self.wfile.write(data)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Keeps the stdlib error path (bad request line, unknown method) in the problem format."""
        if code == 501 and getattr(self, "path", None):
            return self._dispatch()
        self.close_connection = True
        self._send_problem(ProblemError(int(code), "invalid-request", "HTTP request error", "Request rejected."))

    def log_message(self, format: str, *args: Any) -> None:
        return
