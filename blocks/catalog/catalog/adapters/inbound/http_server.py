"""Inbound HTTP adapter for catalog discovery API."""

from __future__ import annotations

import json
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from catalog import BLOCK_NAME
from catalog.application.service import CatalogService
from catalog.domain.errors import (
    BlockNotFoundError,
    ContractUnavailableError,
    InvalidLocaleError,
    InvalidShapeError,
)
from catalog.ports.outbound import StructuredLogger

ALLOWED_METHODS = "GET, HEAD"
PROBLEM_CONTENT_TYPE = "application/problem+json"
SEARCH_PARAMETERS = frozenset({"query", "shape", "locale"})
LOCALE_ONLY = frozenset({"locale"})
NO_PARAMETERS: frozenset[str] = frozenset()


class HttpProblem(Exception):
    """An RFC 9457 problem; each error code maps to exactly one HTTP status."""

    def __init__(self, status: int, code: str, title: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.body = {
            "type": f"urn:block:{BLOCK_NAME}:error:{code}",
            "title": title,
            "status": status,
            "detail": detail,
        }


class CatalogHttpServer(ThreadingHTTPServer):
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(self, address: tuple[str, int], service: CatalogService, logger: StructuredLogger) -> None:
        self.service = service
        self.logger = logger
        super().__init__(address, CatalogRequestHandler)

    def handle_error(self, request, client_address) -> None:
        self.logger.log("error", "http connection error", error_type=type(sys.exc_info()[1]).__name__)


class CatalogRequestHandler(BaseHTTPRequestHandler):
    server: CatalogHttpServer
    timeout = 30

    def do_GET(self) -> None:
        try:
            status, body = self._route()
        except HttpProblem as problem:
            self._send_problem(problem)
        except Exception as exc:
            self.server.logger.log("error", "unhandled catalog error", error_type=type(exc).__name__)
            self._send_problem(HttpProblem(500, "internal-error", "Internal error", "Unexpected server error."))
        else:
            self._send(status, body, "application/json")

    do_HEAD = do_GET

    def _route(self) -> tuple[int, Any]:
        parsed = urlsplit(self.path)
        segments = [unquote(segment) for segment in parsed.path.split("/")[1:]]
        service = self.server.service
        if segments == ["health"]:
            _read_query(parsed.query, NO_PARAMETERS)
            healthy, payload = service.health()
            return (200 if healthy else 503), payload
        if segments[:2] != ["v1", "blocks"] or "" in segments:
            raise _route_not_found()
        try:
            if len(segments) == 2:
                query = _read_query(parsed.query, SEARCH_PARAMETERS)
                blocks = service.search(query.get("query", ""), query.get("shape"), query.get("locale"))
                return 200, {"blocks": blocks}
            if len(segments) == 3:
                query = _read_query(parsed.query, LOCALE_ONLY)
                return 200, service.describe(segments[2], query.get("locale"))
            if len(segments) == 5 and segments[3] == "contracts":
                query = _read_query(parsed.query, LOCALE_ONLY)
                service.resolve_locale(query.get("locale"))
                return 200, service.get_contract(segments[2], segments[4])
        except InvalidShapeError as exc:
            raise HttpProblem(422, "invalid-shape", "Invalid shape", str(exc)) from None
        except InvalidLocaleError as exc:
            raise HttpProblem(422, "invalid-locale", "Invalid locale", str(exc)) from None
        except BlockNotFoundError:
            raise HttpProblem(404, "block-not-found", "Block not found", "Check /v1/blocks for available blocks.") from None
        except ContractUnavailableError:
            raise HttpProblem(404, "contract-unavailable", "Contract unavailable", "Contract not declared or unreadable.") from None
        raise _route_not_found()

    def _send_problem(self, problem: HttpProblem) -> None:
        self._send(problem.status, problem.body, PROBLEM_CONTENT_TYPE)

    def _send(self, status: int, body: Any, content_type: str) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        if status == 405:
            self.send_header("Allow", ALLOWED_METHODS)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Answer the errors raised by the standard library parser with the same problem format."""
        self.close_connection = True
        if self.request_version == "HTTP/0.9":
            self.request_version = self.protocol_version
        if code == HTTPStatus.NOT_IMPLEMENTED:
            detail = f"Method {self.command} is not supported; use {ALLOWED_METHODS}."
            self._send_problem(HttpProblem(405, "method-not-allowed", "Method not allowed", detail))
            return
        status = HTTPStatus(code)
        slug = status.phrase.lower().replace(" ", "-")
        self._send_problem(HttpProblem(int(status), slug, status.phrase, status.description or status.phrase))

    def log_message(self, format: str, *args: Any) -> None:
        return


def _route_not_found() -> HttpProblem:
    return HttpProblem(404, "route-not-found", "Route not found", "See contracts/openapi.json.")


def _read_query(raw_query: str, allowed: frozenset[str]) -> dict[str, str]:
    """Parse the query string, rejecting undeclared and repeated parameters."""
    values: dict[str, str] = {}
    for name, value in parse_qsl(raw_query, keep_blank_values=True):
        if name not in allowed:
            expected = ", ".join(sorted(allowed)) or "none"
            raise HttpProblem(400, "invalid-query", "Invalid query", f"Unknown query parameter; accepted: {expected}.")
        if name in values:
            raise HttpProblem(400, "invalid-query", "Invalid query", f"Query parameter {name} is repeated.")
        values[name] = value
    return values
