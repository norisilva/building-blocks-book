"""Inbound HTTP health probe server for communication."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from communication import BLOCK_NAME
from communication.domain.resilience import ResilienceStateMachine

ALLOWED_METHODS = "GET"
PROBLEM_SLUGS = {400: "bad-request", 404: "not-found", 405: "method-not-allowed"}


class HealthHttpServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], state: ResilienceStateMachine) -> None:
        self.state = state
        super().__init__(address, HealthRequestHandler)


class HealthRequestHandler(BaseHTTPRequestHandler):
    """Serves GET /health. Every other outcome goes through send_error as an RFC 9457 problem."""

    server: HealthHttpServer
    timeout = 10

    def do_GET(self) -> None:
        if self.path.partition("?")[0] != "/health":
            self.send_error(HTTPStatus.NOT_FOUND, explain="Only GET /health is exposed.")
            return
        payload = self.server.state.snapshot()
        status = HTTPStatus.SERVICE_UNAVAILABLE if payload["status"] == "unavailable" else HTTPStatus.OK
        self._send(status, payload, "application/json")

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Single problem responder, also used by the standard library for malformed requests."""
        status = int(code)
        headers = {"Connection": "close"}
        if status == HTTPStatus.NOT_IMPLEMENTED:  # the standard library answer to a method without handler
            status, explain = int(HTTPStatus.METHOD_NOT_ALLOWED), "Only GET is supported."
        if status == HTTPStatus.METHOD_NOT_ALLOWED:
            headers["Allow"] = ALLOWED_METHODS
        problem = {
            "type": f"urn:block:{BLOCK_NAME}:error:{PROBLEM_SLUGS.get(status, f'http-{status}')}",
            "title": HTTPStatus(status).phrase,
            "status": status,
            "detail": explain or message or HTTPStatus(status).description,
        }
        if self.request_version == "HTTP/0.9":  # unparsed request line: still answer with a status line
            self.request_version = "HTTP/1.0"
        self.close_connection = True
        self._send(status, problem, "application/problem+json", headers)

    def _send(self, status: int, body: Any, content_type: str, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return
