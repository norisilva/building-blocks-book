"""Inbound HTTP health probe server for distributor."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from distributor import BLOCK_NAME
from distributor.domain.resilience import ResilienceStateMachine

HEALTH_PATH = "/health"
ALLOWED_METHODS = "GET"
PROBLEM_SLUGS = {404: "not-found", 405: "method-not-allowed"}


class HealthHttpServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], state: ResilienceStateMachine) -> None:
        self.state = state
        super().__init__(address, HealthRequestHandler)


class HealthRequestHandler(BaseHTTPRequestHandler):
    server: HealthHttpServer
    timeout = 10

    def do_GET(self) -> None:
        if self.path.partition("?")[0] != HEALTH_PATH:
            self._send_problem(404, "Only GET /health is exposed.")
            return
        payload = self.server.state.snapshot()
        self._send(503 if payload["status"] == "unavailable" else 200, payload, "application/json")

    def _method_not_allowed(self) -> None:
        self._send_problem(405, f"Method {self.command} is not supported.")

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _method_not_allowed

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Keeps the errors raised by the HTTP library in the same problem format as the rest."""
        if code == HTTPStatus.NOT_IMPLEMENTED:
            self.command = self.command or "GET"
            self._method_not_allowed()
            return
        self.command = self.command or "GET"
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            self.request_version = "HTTP/1.0"  # an HTTP/0.9 answer would carry no status line or headers
        self.close_connection = True
        self._send_problem(code, message or HTTPStatus(code).phrase)

    def _send_problem(self, status: int, detail: str) -> None:
        problem = {
            "type": f"urn:block:{BLOCK_NAME}:error:{PROBLEM_SLUGS.get(status, f'http-{status}')}",
            "title": HTTPStatus(status).phrase,
            "status": status,
            "detail": detail,
        }
        headers = {"Allow": ALLOWED_METHODS} if status == 405 else {}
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
