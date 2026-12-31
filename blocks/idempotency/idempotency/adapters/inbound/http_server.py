"""Inbound HTTP adapter translating REST routes into IdempotencyService calls."""

from __future__ import annotations

import json
import math
import os
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote

from idempotency import BLOCK_NAME
from idempotency.adapters.outbound.observability import utc_iso
from idempotency.application.service import IdempotencyService
from idempotency.domain.errors import (
    AlreadyCompletedError,
    InvalidKeyError,
    InvalidTtlError,
    KeyNotFoundError,
    MissingOwnerError,
    OwnerMismatchError,
    StorageConfigurationError,
    StorageUnavailableError,
)
from idempotency.domain.models import KeyRecord, KeyStatus
from idempotency.ports.outbound import StructuredLogger

MAX_DISCARD_BYTES = 1_048_576
KEY_SEGMENT = "([^/]*)"

ROUTES = (
    (re.compile("/health"), {"GET": "_get_health"}),
    (re.compile(f"/v1/keys/{KEY_SEGMENT}"), {"GET": "_get_key", "PUT": "_reserve_key", "DELETE": "_release_key"}),
    (re.compile(f"/v1/keys/{KEY_SEGMENT}/completion"), {"POST": "_complete_key"}),
)

# One HTTP status per problem type.
PROBLEMS = {
    "malformed-body": (400, "Malformed body"),
    "invalid-key": (400, "Invalid key"),
    "not-found": (404, "Not found"),
    "method-not-allowed": (405, "Method not allowed"),
    "key-in-progress": (409, "Key in progress"),
    "owner-mismatch": (409, "Owner mismatch"),
    "already-completed": (409, "Key already completed"),
    "payload-too-large": (413, "Payload too large"),
    "invalid-body": (422, "Invalid body"),
    "invalid-ttl": (422, "Invalid TTL duration"),
    "missing-owner": (422, "Missing owner token"),
    "internal-error": (500, "Internal error"),
    "storage-unavailable": (503, "Storage unavailable"),
}

DOMAIN_PROBLEMS = {
    InvalidKeyError: "invalid-key",
    InvalidTtlError: "invalid-ttl",
    MissingOwnerError: "missing-owner",
    KeyNotFoundError: "not-found",
    OwnerMismatchError: "owner-mismatch",
    AlreadyCompletedError: "already-completed",
    StorageUnavailableError: "storage-unavailable",
}

# Rejections raised by the HTTP parser itself, before any route is known.
PROTOCOL_PROBLEMS = {
    400: "bad-request",
    408: "request-timeout",
    414: "uri-too-long",
    431: "request-header-fields-too-large",
    505: "http-version-not-supported",
}

STORAGE_UNAVAILABLE_DETAIL = "Key storage is unavailable. Retry later."
INTERNAL_ERROR_DETAIL = "Unexpected server error."


class HttpError(Exception):
    def __init__(
        self,
        code: str,
        detail: str,
        headers: dict[str, str] | None = None,
        extensions: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.headers = headers or {}
        self.extensions = extensions or {}


class IdempotencyHttpServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        address: tuple[str, int],
        service: IdempotencyService,
        logger: StructuredLogger,
        max_body_bytes: int = 4096,
        request_timeout_seconds: float = 30.0,
    ) -> None:
        self.service = service
        self.logger = logger
        self.max_body_bytes = max_body_bytes
        self.request_timeout_seconds = request_timeout_seconds
        super().__init__(address, IdempotencyRequestHandler)

    def handle_error(self, request, client_address) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionError, TimeoutError)):
            # A client that gives up is not a defect of the block.
            return self.logger.log("info", "client disconnected", error_type=type(error).__name__)
        self.logger.log("error", "http handler error", error_type=type(error).__name__)


class IdempotencyRequestHandler(BaseHTTPRequestHandler):
    server: IdempotencyHttpServer

    def setup(self) -> None:
        self.timeout = self.server.request_timeout_seconds
        super().setup()

    def do_GET(self) -> None:
        self._dispatch()

    do_PUT = do_POST = do_DELETE = do_GET

    def _dispatch(self) -> None:
        path, _, self._query = self.path.partition("?")
        try:
            body = self._read_body()
            match, handlers = _find_route(path)
            if self.command not in handlers:
                raise _method_not_allowed(handlers)
            getattr(self, handlers[self.command])(*map(unquote, match.groups()), body)
        except HttpError as err:
            self._respond_problem(err.code, err.detail, err.headers, err.extensions)
        except tuple(DOMAIN_PROBLEMS) as err:
            self._respond_domain_problem(err)
        except (ConnectionError, TimeoutError) as err:
            # The client is gone: there is nobody to answer, and it is not a defect of the block.
            self.close_connection = True
            self.server.logger.log("info", "client disconnected", error_type=type(err).__name__)
        except Exception as err:  # a defect must still answer the caller; the cause goes to the log only
            self.server.logger.log("error", "unhandled http error", error_type=type(err).__name__)
            self._respond_problem("internal-error", INTERNAL_ERROR_DETAIL)

    def _respond_domain_problem(self, err: Exception) -> None:
        code = next(code for kind, code in DOMAIN_PROBLEMS.items() if isinstance(err, kind))
        if code != "storage-unavailable":
            return self._respond_problem(code, str(err))
        reason = "storage-configuration" if isinstance(err, StorageConfigurationError) else code
        self.server.logger.log("error", code, reason=reason, detail=str(err))
        self._respond_problem(code, STORAGE_UNAVAILABLE_DETAIL)

    def _get_health(self, _raw_body: bytes) -> None:
        healthy, payload = self.server.service.health()
        self._respond(200 if healthy else 503, payload)

    def _reserve_key(self, key: str, raw_body: bytes) -> None:
        payload = _parse_json_object(raw_body, allow_empty=True)
        allowed = {"lease_seconds", "retention_seconds"}
        if not set(payload).issubset(allowed):
            raise HttpError("invalid-body", "Only lease_seconds and retention_seconds are accepted.")
        result = self.server.service.reserve(
            key,
            lease_seconds=payload.get("lease_seconds"),
            retention_seconds=payload.get("retention_seconds"),
        )
        body = _serialize_record(result.record)
        if result.created:
            self._respond(201, {**body, "owner": result.record.owner})
        elif result.record.status is KeyStatus.COMPLETED:
            self._respond(200, body)
        else:
            raise HttpError(
                "key-in-progress",
                "Another caller holds the lease. Retry after the indicated delay.",
                headers={"Retry-After": str(max(1, math.ceil(result.remaining_seconds)))},
                extensions={"key_status": body["status"], "expires_at": body["expires_at"]},
            )

    def _complete_key(self, key: str, raw_body: bytes) -> None:
        payload = _parse_json_object(raw_body, allow_empty=False)
        if set(payload) != {"owner"}:
            raise HttpError("invalid-body", "Body must contain only owner.")
        self.server.service.complete(key, payload.get("owner"))
        self._respond(204)

    def _release_key(self, key: str, _raw_body: bytes) -> None:
        owner = parse_qs(self._query).get("owner", [None])[0]
        self.server.service.release(key, owner)
        self._respond(204)

    def _get_key(self, key: str, _raw_body: bytes) -> None:
        record = self.server.service.get(key)
        self._respond(200, _serialize_record(record))

    def _read_body(self) -> bytes:
        declared = self.headers.get_all("Content-Length") or ["0"]
        raw_len = declared[0]
        if "Transfer-Encoding" in self.headers or len(declared) > 1 or not re.fullmatch(r"[0-9]{1,18}", raw_len):
            # A repeated Content-Length is refused even with equal values: two readers may frame it differently.
            raise HttpError("malformed-body", "A single valid Content-Length is required.")
        length = int(raw_len)
        if length > self.server.max_body_bytes:
            self.rfile.read(min(length, MAX_DISCARD_BYTES))
            raise HttpError("payload-too-large", "Body exceeds configured limit.")
        data = self.rfile.read(length)
        if len(data) < length:
            raise HttpError("malformed-body", "Body shorter than Content-Length.")
        return data

    def _respond_problem(
        self,
        code: str,
        detail: str,
        headers: dict[str, str] | None = None,
        extensions: dict[str, Any] | None = None,
    ) -> None:
        status, title = PROBLEMS[code]
        self._respond_problem_document(status, code, title, detail, headers, extensions)

    def _respond_problem_document(
        self,
        status: int,
        code: str,
        title: str,
        detail: str,
        headers: dict[str, str] | None = None,
        extensions: dict[str, Any] | None = None,
    ) -> None:
        problem = {
            "type": f"urn:block:{BLOCK_NAME}:error:{code}",
            "title": title,
            "status": status,
            "detail": detail,
            **(extensions or {}),
        }
        self._respond(status, problem, headers=headers, content_type="application/problem+json")

    def _respond(
        self,
        status: int,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        content_type: str = "application/json",
    ) -> None:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if status != 204 and self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Answers parser-level rejections; the request body was not read, so the connection is closed."""
        self.close_connection = True
        if self.request_version == "HTTP/0.9":
            # An unparsable request line leaves the stdlib in HTTP/0.9 mode, which would drop status and headers.
            self.request_version = "HTTP/1.0"
        closing = {"Connection": "close"}
        if code == HTTPStatus.NOT_IMPLEMENTED:
            return self._respond_unsupported_method(closing)
        status = HTTPStatus(code)
        problem_code = PROTOCOL_PROBLEMS.get(status.value, f"http-{status.value}")
        self._respond_problem_document(status.value, problem_code, status.phrase, "Request rejected.", closing)

    def _respond_unsupported_method(self, headers: dict[str, str]) -> None:
        try:
            _, handlers = _find_route(self.path.partition("?")[0])
            error = _method_not_allowed(handlers)
        except HttpError as err:
            error = err
        self._respond_problem(error.code, error.detail, {**headers, **error.headers})

    def log_message(self, format: str, *args: Any) -> None:
        return


def _find_route(path: str) -> tuple[re.Match[str], dict[str, str]]:
    for pattern, handlers in ROUTES:
        match = pattern.fullmatch(path)
        if match:
            return match, handlers
    raise HttpError("not-found", "Requested route does not exist.")


def _method_not_allowed(handlers: dict[str, str]) -> HttpError:
    allow = ", ".join(handlers)
    return HttpError("method-not-allowed", f"Allowed methods: {allow}.", headers={"Allow": allow})


def _serialize_record(record: KeyRecord) -> dict[str, str]:
    return {
        "status": record.status.value,
        "expires_at": utc_iso(math.ceil(record.expires_at)),
    }


def _parse_json_object(raw: bytes, allow_empty: bool) -> dict[str, Any]:
    if not raw:
        if allow_empty:
            return {}
        raise HttpError("malformed-body", "JSON object body is required.")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise HttpError("malformed-body", "Invalid UTF-8 JSON body.") from None
    if not isinstance(parsed, dict):
        raise HttpError("invalid-body", "Body must be a JSON object.")
    return parsed
