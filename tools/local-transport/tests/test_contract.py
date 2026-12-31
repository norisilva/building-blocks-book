"""Contract test: every response of the real server must be declared in contracts/openapi.json."""

from __future__ import annotations

import json
import re
import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from local_transport.server import TransportRequestHandler
from tests.support import MESSAGES, SUBSCRIPTION, HttpServerTestCase, sample_event

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "contracts" / "openapi.json"
OPERATION_METHODS = ("get", "put", "post", "delete", "patch", "head", "options")
OVERSIZED_BODY = b'{"padding": "' + b"x" * 262_144 + b'"}'
JSON_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
}


def load_contract() -> dict:
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


class SchemaChecker:
    """Small JSON Schema subset: enough for the response schemas of this contract."""

    def __init__(self, document: dict) -> None:
        self._document = document

    def resolve(self, node: dict) -> dict:
        while "$ref" in node:
            target: Any = self._document
            for part in node["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            node = target
        return node

    def errors(self, value: Any, schema: dict, where: str = "$") -> list[str]:
        schema = self.resolve(schema)
        found: list[str] = []
        expected = schema.get("type")
        if expected and not self._has_type(value, expected):
            return [f"{where}: expected {expected}, got {type(value).__name__}"]
        if "enum" in schema and value not in schema["enum"]:
            found.append(f"{where}: {value!r} not in {schema['enum']}")
        if isinstance(value, dict):
            found += self._object_errors(value, schema, where)
        if isinstance(value, list) and "items" in schema:
            for index, item in enumerate(value):
                found += self.errors(item, schema["items"], f"{where}[{index}]")
        return found

    def _object_errors(self, value: dict, schema: dict, where: str) -> list[str]:
        properties = schema.get("properties", {})
        found = [f"{where}: missing {name}" for name in schema.get("required", []) if name not in value]
        name_pattern = schema.get("propertyNames", {}).get("pattern")
        for name, item in value.items():
            if name in properties:
                found += self.errors(item, properties[name], f"{where}.{name}")
            elif schema.get("additionalProperties") is False:
                found.append(f"{where}: undeclared field {name}")
            if name_pattern and not re.search(name_pattern, name):
                found.append(f"{where}: field name {name} violates {name_pattern}")
        return found

    @staticmethod
    def _has_type(value: Any, expected: str) -> bool:
        if isinstance(value, bool) and expected != "boolean":
            return False
        return isinstance(value, JSON_TYPES[expected])


class TestContractDocument(unittest.TestCase):
    def setUp(self) -> None:
        self.contract = load_contract()
        self.checker = SchemaChecker(self.contract)

    def _operations(self):
        for template, item in self.contract["paths"].items():
            for method in OPERATION_METHODS:
                if method in item:
                    yield template, item, item[method]

    def test_is_open_api_3_1_with_components(self) -> None:
        self.assertRegex(self.contract["openapi"], r"^3\.1\.\d+$")
        self.assertIn("Problem", self.contract["components"]["schemas"])

    def test_every_templated_path_declares_its_parameters(self) -> None:
        for template, item, operation in self._operations():
            declared = {
                self.checker.resolve(parameter)["name"]
                for parameter in item.get("parameters", []) + operation.get("parameters", [])
                if self.checker.resolve(parameter)["in"] == "path"
            }
            self.assertEqual(declared, set(re.findall(r"\{(\w+)\}", template)), template)

    def test_every_local_reference_resolves(self) -> None:
        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if "$ref" in node:
                    self.checker.resolve(node)
                for child in node.values():
                    walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)

        walk(self.contract)

    def test_every_error_response_is_a_problem_document(self) -> None:
        for template, _, operation in self._operations():
            for status, response in operation["responses"].items():
                content = self.checker.resolve(response).get("content", {})
                if status.startswith(("4", "5")) and (template, status) != ("/health", "503"):
                    self.assertEqual(list(content), ["application/problem+json"], (template, status))

    def test_position_is_bounded_as_the_server_bounds_it(self) -> None:
        schema = self.contract["components"]["parameters"]["Position"]["schema"]
        self.assertEqual((schema["minimum"], schema["maximum"]), (0, 10**18 - 1))

    def test_method_not_allowed_declares_the_allow_header(self) -> None:
        for template, _, operation in self._operations():
            response = self.checker.resolve(operation["responses"]["405"])
            self.assertIn("Allow", response["headers"], template)


class TestServerHonoursContract(HttpServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.contract = load_contract()
        self.checker = SchemaChecker(self.contract)
        self.observed: set[tuple[str, str, str]] = set()

    def _template_for(self, path: str) -> str:
        plain = path.partition("?")[0]
        for template in self.contract["paths"]:
            if re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", template), plain):
                return template
        self.fail(f"{path} matches no path of the contract")

    def check(self, method: str, path: str, body: Any = None, expect: int | None = None) -> Any:
        """Calls the server and requires the answer to be declared: status, media type, schema."""
        status, payload, headers = self.call(method, path, body)
        if expect is not None:
            self.assertEqual(status, expect, (method, path, payload))
        template = self._template_for(path)
        item = self.contract["paths"][template]
        operation = item.get(method.lower())
        if operation is None:
            self.assertEqual(status, 405, f"{method} {template} is not in the contract")
            operation = next(item[name] for name in OPERATION_METHODS if name in item)
            self.assertEqual(
                headers["allow"].split(", "), sorted(name.upper() for name in OPERATION_METHODS if name in item)
            )
        else:
            self.observed.add((template, method.lower(), str(status)))
        self.assertIn(str(status), operation["responses"], f"{method} {template} answered {status}")
        response = self.checker.resolve(operation["responses"][str(status)])
        if payload is None:
            self.assertNotIn("content", response, (method, template, status))
            return None
        media_type = headers["content-type"]
        self.assertIn(media_type, response.get("content", {}), (method, template, status))
        problems = self.checker.errors(payload, response["content"][media_type]["schema"])
        self.assertEqual(problems, [], (method, template, status))
        return payload

    def _drive_success_and_client_errors(self) -> None:
        missing = "/v1/topics/orders.a/subscriptions/absent"
        self.check("GET", "/health", expect=200)
        self.check("PUT", SUBSCRIPTION, {"max_deliveries": 3}, expect=201)
        self.check("PUT", SUBSCRIPTION, None, expect=200)
        self.check("PUT", SUBSCRIPTION, [], expect=400)
        self.check("PUT", SUBSCRIPTION, {"unknown": 1}, expect=422)
        self.check("PUT", SUBSCRIPTION, OVERSIZED_BODY, expect=413)

        extended = sample_event("evt-1", subject="order/1", correlationid="c-1", deliveries=2, dedupverified=True)
        self.check("POST", MESSAGES, extended, expect=202)
        self.check("POST", MESSAGES, sample_event("evt-2"), expect=202)
        self.check("POST", MESSAGES, {"id": "no-specversion"}, expect=400)
        self.check("POST", MESSAGES, OVERSIZED_BODY, expect=413)
        self.check("GET", "/v1/topics", expect=200)
        self.check("GET", "/health", expect=200)

        extension = {"receipts": [], "visibility_timeout_seconds": 30}
        for action, valid in (
            ("reads", {"max": 1}), ("acks", {"receipts": []}), ("nacks", {"receipts": []}), ("extensions", extension)
        ):
            self.check("POST", f"{SUBSCRIPTION}/{action}", b"{not json", expect=400)
            self.check("POST", f"{missing}/{action}", valid, expect=404)
            self.check("POST", f"{SUBSCRIPTION}/{action}", OVERSIZED_BODY, expect=413)
        self.check("POST", SUBSCRIPTION + "/reads", [], expect=400)
        self.check("POST", SUBSCRIPTION + "/reads", {"max": 0}, expect=422)
        self.check("POST", SUBSCRIPTION + "/acks", {"receipts": "r"}, expect=422)
        self.check("POST", SUBSCRIPTION + "/nacks", {"receipts": [], "permanent": 1}, expect=422)
        self.check("POST", SUBSCRIPTION + "/extensions", {"receipts": [], "visibility_timeout_seconds": 0}, expect=422)
        self.check("POST", "/v1/topics/UPPER/subscriptions/sub-a/extensions", extension, expect=400)

        first = self.check("POST", SUBSCRIPTION + "/reads", {"max": 1}, expect=200)["messages"][0]
        self.check("POST", SUBSCRIPTION + "/acks", {"receipts": [first["receipt"], "rcpt-unknown"]}, expect=200)
        second = self.check("POST", SUBSCRIPTION + "/reads", {"max": 1}, expect=200)["messages"][0]
        held = {"receipts": [second["receipt"], "rcpt-unknown"], "visibility_timeout_seconds": 60}
        self.assertEqual(
            self.check("POST", SUBSCRIPTION + "/extensions", held, expect=200),
            {"extended": [second["receipt"]], "expired": ["rcpt-unknown"]},
        )
        rejection = {"receipts": [second["receipt"]], "permanent": True, "reason": "poison"}
        self.check("POST", SUBSCRIPTION + "/nacks", rejection, expect=200)

        dead = self.check("GET", SUBSCRIPTION + "/dlq?max=10", expect=200)["dead_letters"][0]
        self.check("GET", "/v1/topics/UPPER/subscriptions/sub-a/dlq", expect=400)
        self.check("GET", missing + "/dlq", expect=404)
        self.check("GET", SUBSCRIPTION + "/dlq?max=0", expect=422)
        self.check("POST", "/v1/topics/UPPER/subscriptions/sub-a/dlq/1/requeue", expect=400)
        self.check("POST", SUBSCRIPTION + "/dlq/999/requeue", expect=404)
        self.check("POST", SUBSCRIPTION + "/dlq/abc/requeue", expect=422)
        self.check("POST", f"{SUBSCRIPTION}/dlq/{dead['position']}/requeue", expect=204)

    def _drive_wrong_methods(self) -> None:
        for method, path in (
            ("POST", "/health"), ("DELETE", "/v1/topics"), ("GET", MESSAGES), ("GET", SUBSCRIPTION),
            ("GET", SUBSCRIPTION + "/reads"), ("GET", SUBSCRIPTION + "/acks"), ("GET", SUBSCRIPTION + "/nacks"),
            ("GET", SUBSCRIPTION + "/extensions"), ("POST", SUBSCRIPTION + "/dlq"), ("GET", SUBSCRIPTION + "/dlq/1/requeue"),
        ):
            self.check(method, path, expect=405)

    def _drive_locked_storage(self) -> None:
        foreign = sqlite3.connect(self.db_path, isolation_level=None)
        self.addCleanup(foreign.close)
        foreign.execute("BEGIN IMMEDIATE")
        with mock.patch("local_transport.store.STORAGE_WAIT_SECONDS", 0.2):
            for method, path, body in (
                ("GET", "/health", None), ("GET", "/v1/topics", None), ("POST", MESSAGES, sample_event()),
                ("PUT", SUBSCRIPTION, None), ("POST", SUBSCRIPTION + "/reads", None),
                ("POST", SUBSCRIPTION + "/acks", {"receipts": []}),
                ("POST", SUBSCRIPTION + "/nacks", {"receipts": []}),
                ("POST", SUBSCRIPTION + "/extensions", {"receipts": [], "visibility_timeout_seconds": 30}),
                ("GET", SUBSCRIPTION + "/dlq", None), ("POST", SUBSCRIPTION + "/dlq/1/requeue", None),
            ):
                self.check(method, path, body, expect=503)
        foreign.execute("ROLLBACK")

    def _drive_unexpected_failure(self) -> None:
        """No request reaches the 500 branch by itself, so a defect is planted behind every operation."""
        defect = mock.patch.object(TransportRequestHandler, "_routes", side_effect=RuntimeError("planted"))
        with defect, mock.patch("local_transport.server.log_json") as log:
            for template, item in self.contract["paths"].items():
                for method in (name for name in OPERATION_METHODS if name in item):
                    path = re.sub(r"\{\w+\}", "1", template)
                    problem = self.check(method.upper(), path, expect=500)
                    self.assertEqual(problem["type"], "urn:tool:local-transport:error:internal-error")
        self.assertEqual(log.call_args.kwargs, {"error_type": "RuntimeError"})

    def test_every_answer_is_declared_and_every_declared_status_is_real(self) -> None:
        self._drive_success_and_client_errors()
        self._drive_wrong_methods()
        self._drive_locked_storage()
        self._drive_unexpected_failure()
        declared = {
            (template, method, status)
            for template, item in self.contract["paths"].items()
            for method in OPERATION_METHODS
            if method in item
            for status in item[method]["responses"]
            if status != "405"
        }
        self.assertEqual(declared - self.observed, set(), "declared in the contract but never answered")

    def test_malformed_numbers_never_reach_the_internal_error(self) -> None:
        self.check("PUT", SUBSCRIPTION, None, expect=201)
        for number in ("%C2%B2", "9" * 5000, "1" * 19):
            self.check("POST", f"{SUBSCRIPTION}/dlq/{number}/requeue", expect=422)
            self.check("GET", f"{SUBSCRIPTION}/dlq?max={number}", expect=422)

    def test_invalid_parameter_has_a_single_status(self) -> None:
        status, payload, _ = self.call("POST", SUBSCRIPTION + "/dlq/abc/requeue")
        self.assertEqual((status, payload["type"].rpartition(":")[2]), (422, "invalid-parameter"))


if __name__ == "__main__":
    unittest.main()
