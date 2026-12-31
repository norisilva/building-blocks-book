"""HTTP adapter exposing /health with RFC 9457 problem responses for everything else."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from __NAME__.application.health_service import HealthService

ALLOWED_METHODS = "GET"


class BlockHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], service: HealthService) -> None:
        super().__init__(address, BlockRequestHandler)
        self.service = service


class BlockRequestHandler(BaseHTTPRequestHandler):
    timeout = 30
    server: BlockHttpServer

    def do_GET(self) -> None:
        if self.path.partition("?")[0] == "/health":
            self._send(200, self.server.service.report().as_dict(), "application/json")
        else:
            self._problem(404, "not-found", "Route not found")

    def _method_not_allowed(self) -> None:
        self._problem(405, "method-not-allowed", f"Only {ALLOWED_METHODS} is supported", {"Allow": ALLOWED_METHODS})

    do_POST = do_PUT = do_PATCH = do_DELETE = _method_not_allowed

    def _problem(self, status: int, kind: str, detail: str, headers: dict[str, str] | None = None) -> None:
        body = {"type": f"urn:__NAME__:error:{kind}", "title": kind, "status": status, "detail": detail}
        self._send(status, body, "application/problem+json", headers or {})

    def _send(self, status: int, body: Any, content_type: str, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return
