"""Drives the real HTTP server and requires every observed response to be declared in the OpenAPI contract."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import unittest
from pathlib import Path
from typing import Any

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.adapters.outbound.memory_store import InMemoryKeyRepository
from idempotency.application.service import IdempotencyService
from idempotency.domain.errors import StorageUnavailableError
from idempotency.domain.policies import KeyPolicy, TtlPolicy
from tests.schema_validator import schema_errors

CONTRACT = json.loads((Path(__file__).resolve().parents[1] / "contracts" / "openapi.json").read_text(encoding="utf-8"))
PROBLEM_JSON = "application/problem+json"
PROBLEM_SCHEMA = {"$ref": "#/components/schemas/Problem"}
MAX_BODY_BYTES = 256
HTTP_METHODS = {"get", "put", "post", "delete", "patch", "head", "options", "trace"}


class NullLogger:
    def log(self, level: str, message: str, **fields: object) -> None:
        return


class UnavailableRepository:
    def _fail(self, *_args: object) -> None:
        raise StorageUnavailableError("connection string with secret")

    reserve = complete = release = get = check_health = _fail


class BrokenRepository:
    def _fail(self, *_args: object) -> None:
        raise RuntimeError("defect with internal detail")

    reserve = complete = release = get = _fail


class RecordingLogger:
    def __init__(self) -> None:
        self.entries: list[tuple[str, str, dict[str, object]]] = []

    def log(self, level: str, message: str, **fields: object) -> None:
        self.entries.append((level, message, fields))


class Response:
    def __init__(self, method: str, path: str, raw: http.client.HTTPResponse) -> None:
        self.method = method.lower()
        self.path = path.partition("?")[0]
        self.status = raw.status
        self.headers = {name.lower(): value for name, value in raw.getheaders()}
        self.content_type = self.headers.get("content-type")
        self.raw_body = raw.read()
        self.body = json.loads(self.raw_body) if self.raw_body else None


def resolve(node: Any) -> Any:
    """Inlines local references so the block validator can stay reference-free."""
    if isinstance(node, list):
        return [resolve(item) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        target: Any = CONTRACT
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return resolve(target)
    return {name: resolve(item) for name, item in node.items()}


def path_template(path: str) -> str | None:
    if path == "/health":
        return path
    parts = path.split("/")
    if parts[:3] == ["", "v1", "keys"] and len(parts) == 4:
        return "/v1/keys/{key}"
    if parts[:3] == ["", "v1", "keys"] and len(parts) == 5 and parts[4] == "completion":
        return "/v1/keys/{key}/completion"
    return None


def declared_methods(template: str) -> list[str]:
    return [name.upper() for name in CONTRACT["paths"][template] if name in HTTP_METHODS]


class HttpContractCase(unittest.TestCase):
    repository_factory = InMemoryKeyRepository
    max_body_bytes = MAX_BODY_BYTES

    def setUp(self) -> None:
        self.logger = RecordingLogger()
        service = IdempotencyService(self.repository_factory(), KeyPolicy(), TtlPolicy(), NullLogger())
        self.server = IdempotencyHttpServer(("127.0.0.1", 0), service, self.logger, max_body_bytes=self.max_body_bytes)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.observed: list[Response] = []

    def call(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> Response:
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode("utf-8")
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body=data, headers=headers or {})
        response = Response(method, path, connection.getresponse())
        self.observed.append(response)
        self.assert_declared(response)
        return response

    def reserve(self, key: str) -> str:
        return self.call("PUT", f"/v1/keys/{key}", {}).body["owner"]

    def assert_declared(self, response: Response) -> None:
        template = path_template(response.path)
        label = f"{response.method.upper()} {response.path} -> {response.status}"
        if template is None:
            return self.assert_problem(response, 404, "not-found")
        operation = resolve(CONTRACT["paths"][template]).get(response.method)
        if operation is None:
            self.assertEqual(response.status, 405, label)
            if response.method != "head":
                self.assert_problem(response, 405, "method-not-allowed")
            allowed = response.headers.get("allow", "").split(", ")
            return self.assertCountEqual(allowed, declared_methods(template), label)
        self.assertIn(str(response.status), operation["responses"], f"{label} is not declared")
        declared = operation["responses"][str(response.status)]
        for header in declared.get("headers", {}):
            self.assertIn(header.lower(), response.headers, f"{label} lacks header {header}")
        if "content" not in declared:
            return self.assertEqual(response.raw_body, b"", f"{label} must have no body")
        self.assertIn(response.content_type, declared["content"], f"{label} has an undeclared media type")
        errors = schema_errors(response.body, declared["content"][response.content_type]["schema"])
        self.assertEqual(errors, [], label)

    def assert_problem(self, response: Response, status: int, code: str) -> None:
        self.assertEqual(response.status, status)
        self.assertEqual(response.content_type, PROBLEM_JSON)
        self.assertEqual(schema_errors(response.body, resolve(PROBLEM_SCHEMA)), [])
        self.assertEqual(response.body["type"], f"urn:block:idempotency:error:{code}")
        self.assertEqual(response.body["status"], status)


class TestEveryObservedResponseIsDeclared(HttpContractCase):
    def test_successful_lifecycle(self) -> None:
        owner = self.reserve("order-1")
        self.assertEqual(self.call("GET", "/v1/keys/order-1").body["status"], "in_progress")
        self.assertEqual(self.call("POST", "/v1/keys/order-1/completion", {"owner": owner}).status, 204)
        self.assertEqual(self.call("PUT", "/v1/keys/order-1", {}).status, 200)
        self.assertEqual(self.call("DELETE", f"/v1/keys/order-2?owner={self.reserve('order-2')}").status, 204)
        self.assertEqual(self.call("GET", "/health").body["status"], "ok")

    def test_releasing_a_key_that_does_not_exist_is_a_no_op(self) -> None:
        self.assertEqual(self.call("DELETE", "/v1/keys/missing?owner=x").status, 204)

    def test_key_in_progress_is_a_problem_with_retry_after(self) -> None:
        self.reserve("order-1")
        conflict = self.call("PUT", "/v1/keys/order-1", {})
        self.assert_problem(conflict, 409, "key-in-progress")
        self.assertGreaterEqual(int(conflict.headers["retry-after"]), 1)
        self.assertEqual(conflict.body["key_status"], "in_progress")
        self.assertIn("expires_at", conflict.body)

    def test_owner_conflicts_are_problems(self) -> None:
        owner = self.reserve("order-1")
        self.assert_problem(self.call("POST", "/v1/keys/order-1/completion", {"owner": "x"}), 409, "owner-mismatch")
        self.assert_problem(self.call("DELETE", "/v1/keys/order-1?owner=x"), 409, "owner-mismatch")
        self.call("POST", "/v1/keys/order-1/completion", {"owner": owner})
        self.assert_problem(self.call("DELETE", f"/v1/keys/order-1?owner={owner}"), 409, "already-completed")

    def test_client_errors(self) -> None:
        length = {"Content-Length": "abc"}
        cases = [
            (self.call("GET", "/v1/keys/bad%20key"), 400, "invalid-key"),
            (self.call("PUT", "/v1/keys/order-1", b"{not json"), 400, "malformed-body"),
            (self.call("POST", "/v1/keys/order-1/completion"), 400, "malformed-body"),
            (self.call("GET", "/health", headers=length), 400, "malformed-body"),
            (self.call("GET", "/v1/keys/missing"), 404, "not-found"),
            (self.call("POST", "/v1/keys/missing/completion", {"owner": "x"}), 404, "not-found"),
            (self.call("GET", "/v2/unknown"), 404, "not-found"),
            (self.call("PUT", "/v1/keys/order-1", b" " * (MAX_BODY_BYTES + 1)), 413, "payload-too-large"),
            (self.call("PUT", "/v1/keys/order-1", [1]), 422, "invalid-body"),
            (self.call("PUT", "/v1/keys/order-1", {"other": 1}), 422, "invalid-body"),
            (self.call("PUT", "/v1/keys/order-1", {"lease_seconds": -1}), 422, "invalid-ttl"),
            (self.call("POST", "/v1/keys/order-1/completion", {"owner": "x", "y": 1}), 422, "invalid-body"),
            (self.call("POST", "/v1/keys/order-1/completion", {"owner": ""}), 422, "missing-owner"),
            (self.call("DELETE", "/v1/keys/order-1"), 422, "missing-owner"),
        ]
        for response, status, code in cases:
            with self.subTest(request=f"{response.method} {response.path}", code=code):
                self.assert_problem(response, status, code)

    def test_unsupported_methods_answer_405_with_the_allowed_methods(self) -> None:
        cases = [
            ("POST", "/v1/keys/order-1", "GET, PUT, DELETE"),
            ("PATCH", "/v1/keys/order-1", "GET, PUT, DELETE"),
            ("GET", "/v1/keys/order-1/completion", "POST"),
            ("PUT", "/health", "GET"),
            ("DELETE", "/health", "GET"),
            ("OPTIONS", "/health", "GET"),
        ]
        for method, path, allow in cases:
            with self.subTest(method=method, path=path):
                response = self.call(method, path, {} if method in {"POST", "PUT", "PATCH"} else None)
                self.assert_problem(response, 405, "method-not-allowed")
                self.assertEqual(response.headers["allow"], allow)

    def test_head_gets_405_without_a_body(self) -> None:
        response = self.call("HEAD", "/health")
        self.assertEqual((response.status, response.headers["allow"], response.raw_body), (405, "GET", b""))

    def test_unknown_method_on_unknown_route_is_not_found(self) -> None:
        self.assert_problem(self.call("PATCH", "/v2/unknown"), 404, "not-found")

    def test_each_problem_type_has_a_single_status(self) -> None:
        self.test_client_errors()
        self.test_owner_conflicts_are_problems()
        self.test_unsupported_methods_answer_405_with_the_allowed_methods()
        statuses: dict[str, set[int]] = {}
        for response in self.observed:
            if response.content_type == PROBLEM_JSON:
                statuses.setdefault(response.body["type"], set()).add(response.status)
        self.assertEqual({kind: codes for kind, codes in statuses.items() if len(codes) > 1}, {})


class TestProtocolErrorsAreProblems(HttpContractCase):
    def _send_raw(self, request: bytes) -> tuple[int, dict[str, str], dict[str, Any]]:
        with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=5) as client:
            client.sendall(request)
            raw = http.client.HTTPResponse(client)
            raw.begin()
            return raw.status, {name.lower(): value for name, value in raw.getheaders()}, json.loads(raw.read())

    def test_malformed_request_line(self) -> None:
        status, headers, problem = self._send_raw(b"GET /health HTTP/1.1 extra words\r\n\r\n")
        self.assertEqual((status, headers["content-type"]), (400, PROBLEM_JSON))
        self.assertEqual(problem["type"], "urn:block:idempotency:error:bad-request")
        self.assertEqual(headers["connection"], "close")

    def test_request_line_too_long(self) -> None:
        status, headers, problem = self._send_raw(b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n")
        self.assertEqual((status, headers["content-type"]), (414, PROBLEM_JSON))
        self.assertEqual(problem["type"], "urn:block:idempotency:error:uri-too-long")
        self.assertEqual(problem["status"], 414)


class TestStorageOutageIsDeclared(HttpContractCase):
    repository_factory = UnavailableRepository

    def test_every_operation_answers_503_without_leaking_the_storage_error(self) -> None:
        calls = [
            self.call("PUT", "/v1/keys/order-1", {}),
            self.call("GET", "/v1/keys/order-1"),
            self.call("DELETE", "/v1/keys/order-1?owner=x"),
            self.call("POST", "/v1/keys/order-1/completion", {"owner": "x"}),
        ]
        for response in calls:
            self.assert_problem(response, 503, "storage-unavailable")
            self.assertNotIn("secret", response.raw_body.decode("utf-8"))

    def test_health_keeps_its_own_shape_when_unavailable(self) -> None:
        response = self.call("GET", "/health")
        self.assertEqual((response.status, response.content_type), (503, "application/json"))
        self.assertEqual(response.body["status"], "unavailable")


class TestHugeDurationIsAnInvalidTtl(HttpContractCase):
    """A JSON integer too large for a float is an out-of-range duration, never a dropped connection."""

    max_body_bytes = 4096

    def test_both_duration_fields_answer_422(self) -> None:
        huge = b"1" + b"0" * 400
        for field in ("lease_seconds", "retention_seconds"):
            with self.subTest(field=field):
                body = b'{"' + field.encode("ascii") + b'": ' + huge + b"}"
                self.assert_problem(self.call("PUT", f"/v1/keys/huge-{field}", body), 422, "invalid-ttl")
        self.assertEqual(self.call("GET", "/v1/keys/huge-lease_seconds").status, 404)


class TestUnexpectedDefectIsDeclared(HttpContractCase):
    repository_factory = BrokenRepository

    def test_every_key_operation_answers_500_without_leaking_the_defect(self) -> None:
        calls = (
            ("PUT", "/v1/keys/order-1", {}),
            ("GET", "/v1/keys/order-1", None),
            ("DELETE", "/v1/keys/order-1?owner=owner", None),
            ("POST", "/v1/keys/order-1/completion", {"owner": "owner"}),
        )
        for method, path, body in calls:
            with self.subTest(operation=f"{method} {path}"):
                response = self.call(method, path, body)
                self.assert_problem(response, 500, "internal-error")
                self.assertNotIn(b"internal detail", response.raw_body)
        logged = [fields for level, message, fields in self.logger.entries if message == "unhandled http error"]
        self.assertEqual([fields["error_type"] for fields in logged], ["RuntimeError"] * len(calls))


class TestContractDocument(unittest.TestCase):
    def test_every_operation_declares_the_shared_error_statuses(self) -> None:
        for template, item in CONTRACT["paths"].items():
            for method in declared_methods(template):
                with self.subTest(operation=f"{method} {template}"):
                    self.assertLessEqual({"400", "413"}, set(item[method.lower()]["responses"]))

    def test_every_templated_path_declares_its_parameters(self) -> None:
        for template, item in resolve(CONTRACT["paths"]).items():
            names = {parameter["name"] for parameter in item.get("parameters", []) if parameter["in"] == "path"}
            self.assertEqual(names, {part[1:-1] for part in template.split("/") if part.startswith("{")}, template)


if __name__ == "__main__":
    unittest.main()
