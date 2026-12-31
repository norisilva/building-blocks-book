"""HTTP server receiving canonical CloudEvents from ingestion and calling decide()."""

from __future__ import annotations

import copy
import json
import os
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from product.decision import Decision, decide

REQUIRED_FIELDS = ("order_id", "amount_cents", "origin_channel", "contact")
CONTACT_FIELDS = ("email", "phone")
MAX_BODY_BYTES = 262_144
MAX_REASON_LENGTH = 200
PROBLEMS = {
    "not-found": (404, "Not found", "Route not found"),
    "malformed": (400, "Malformed", "Invalid JSON body or Content-Length"),
    "body-too-large": (413, "Body too large", f"Body above {MAX_BODY_BYTES} bytes"),
    "invalid-order": (422, "Invalid order", "Order schema violation"),
    "decision-failed": (500, "Decision failed", "Business rule failed"),
    "invalid-decision": (500, "Invalid decision", "Invalid Decision object"),
}


class RequestProblem(Exception):
    """A request the product refuses; the argument is a key of PROBLEMS."""


def log_json(level: str, message: str, **fields: Any) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "level": level,
        "block": "product",
        "message": message,
        **fields,
    }
    sys.stderr.write(json.dumps(record) + "\n")
    sys.stderr.flush()


class ProductServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


class ProductHandler(BaseHTTPRequestHandler):
    timeout = 30

    def do_GET(self) -> None:
        if self._route() == "/health":
            self._send(200, {"block": "product", "version": "2.0.0", "status": "ok", "ready": True})
            return
        self._send_problem("not-found")

    def do_POST(self) -> None:
        try:
            self._send(200, self._decide_posted_order())
        except RequestProblem as problem:
            self._send_problem(str(problem))

    def _route(self) -> str:
        return self.path.partition("?")[0]

    def _decide_posted_order(self) -> dict[str, Any]:
        if self._route() != "/v1/events":
            raise RequestProblem("not-found")
        event = self._read_event()
        order = event.get("data") if isinstance(event, dict) else None
        if not _valid_order(order):
            raise RequestProblem("invalid-order")
        result = _run_decision(order, event.get("id"))
        return {**order, "decision": "approved" if result.approved else "rejected", "reason": result.reason}

    def _read_event(self) -> Any:
        raw_length = self.headers.get("Content-Length", "0")
        if not (raw_length.isascii() and raw_length.isdigit()):
            raise RequestProblem("malformed")
        length = int(raw_length)
        if length > MAX_BODY_BYTES:
            self.rfile.read(min(length, 2 * MAX_BODY_BYTES))
            self.close_connection = True
            raise RequestProblem("body-too-large")
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise RequestProblem("malformed") from None

    def _send_problem(self, code: str) -> None:
        status, title, detail = PROBLEMS[code]
        problem = {"type": f"urn:product:error:{code}", "title": title, "status": status, "detail": detail}
        self._send(status, problem, "application/problem+json")

    def _send(self, status: int, body: Any, content_type: str = "application/json") -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return


def _run_decision(order: dict[str, Any], event_id: Any) -> Decision:
    """Calls decide() on a copy, so the rule cannot change the order that is answered."""
    try:
        result = decide(copy.deepcopy(order))
    except Exception as exc:
        log_json("error", "decision error", error_type=type(exc).__name__, event_id=event_id)
        raise RequestProblem("decision-failed") from None
    if not _valid_decision(result):
        raise RequestProblem("invalid-decision")
    return result


def _valid_decision(result: Any) -> bool:
    return (
        isinstance(result, Decision)
        and isinstance(result.approved, bool)
        and isinstance(result.reason, str)
        and 1 <= len(result.reason) <= MAX_REASON_LENGTH
    )


def _valid_order(data: Any) -> bool:
    if not isinstance(data, dict) or not all(k in data for k in REQUIRED_FIELDS):
        return False
    if not isinstance(data["order_id"], str) or not data["order_id"]:
        return False
    amt = data["amount_cents"]
    if isinstance(amt, bool) or not isinstance(amt, int) or amt < 0:
        return False
    if not isinstance(data["origin_channel"], str) or not data["origin_channel"]:
        return False
    return _valid_contact(data["contact"])


def _valid_contact(contact: Any) -> bool:
    if not isinstance(contact, dict) or not set(CONTACT_FIELDS).issubset(contact):
        return False
    return all(contact[name] is None or isinstance(contact[name], str) for name in CONTACT_FIELDS)
