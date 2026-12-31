"""HTTP server that receives canonical CloudEvents from ingestion and calls decide()."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from product.decision import decide

MAX_BODY_BYTES = 262144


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
            self._send(200, {"block": "product", "status": "ok", "ready": True})
        else:
            self._problem(404, "not-found", "Route not found")

    def do_POST(self) -> None:
        if self._route() != "/v1/events":
            self._problem(404, "not-found", "Route not found")
            return
        request = self._read_request()
        if request is None:
            return
        try:
            decision = decide(request)
        except Exception as exc:
            log_json("error", "decision error", error_type=type(exc).__name__)
            self._problem(500, "decision-failed", "The decision function raised an error")
            return
        if not isinstance(decision, dict):
            self._problem(500, "invalid-decision", "decide() must return a dict")
            return
        self._send(200, {**request, **decision})

    def _route(self) -> str:
        return self.path.partition("?")[0]

    def _read_request(self) -> dict | None:
        raw_length = self.headers.get("Content-Length", "")
        if not (raw_length.isascii() and raw_length.isdigit()):
            self._problem(400, "malformed", "Content-Length is required")
            return None
        if int(raw_length) > MAX_BODY_BYTES:
            self._problem(413, "too-large", f"Body exceeds {MAX_BODY_BYTES} bytes")
            return None
        try:
            event = json.loads(self.rfile.read(int(raw_length)).decode("utf-8"))
        except (ValueError, RecursionError):
            self._problem(400, "malformed", "Body is not valid JSON")
            return None
        data = event.get("data") if isinstance(event, dict) else None
        if not isinstance(data, dict):
            self._problem(422, "invalid-request", "CloudEvent data must be a JSON object")
            return None
        return data

    def _problem(self, status: int, kind: str, detail: str) -> None:
        body = {"type": f"urn:product:error:{kind}", "title": kind, "status": status, "detail": detail}
        self._send(status, body, "application/problem+json")

    def _send(self, status: int, body: Any, content_type: str = "application/json") -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return
