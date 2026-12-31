"""HTTP behaviour and OpenAPI contract tests driven against the real catalog server."""

from __future__ import annotations

import http.client
import json
import re
import shutil
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from catalog.adapters.inbound.http_server import CatalogHttpServer
from catalog.adapters.outbound.filesystem_repository import FilesystemCatalogRepository
from catalog.application.service import CatalogService
from catalog.domain.errors import InvalidLocaleError
from catalog.domain.search import DEFAULT_STOPWORDS, WeightedFieldsSearchStrategy
from tests.schema_validator import violations

BLOCK_ROOT = Path(__file__).resolve().parents[1]
OPENAPI = json.loads((BLOCK_ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
PROBLEM = "application/problem+json"
ROOTS: dict[str, Path] = {}


class SilentLogger:
    def log(self, level: str, message: str, **fields) -> None:
        return


class Reply:
    def __init__(self, response: http.client.HTTPResponse) -> None:
        self.status = response.status
        self.headers = response.headers
        self.raw = response.read()
        self.content_type = response.headers.get("Content-Type", "")

    def json(self) -> Any:
        return json.loads(self.raw)


def setUpModule() -> None:
    """Serve a private copy of this block only, so sibling blocks under edit cannot affect the suite."""
    scratch = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(scratch.cleanup)
    copy = Path(scratch.name) / "blocks" / "catalog"
    copy.mkdir(parents=True)
    shutil.copy(BLOCK_ROOT / "block.json", copy / "block.json")
    shutil.copytree(BLOCK_ROOT / "contracts", copy / "contracts")
    (Path(scratch.name) / "empty").mkdir()
    ROOTS["blocks"] = copy.parent
    ROOTS["empty"] = Path(scratch.name) / "empty"


def build_service() -> CatalogService:
    repository = FilesystemCatalogRepository((ROOTS["blocks"],))
    strategy = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})
    return CatalogService(repository, strategy, stopwords=DEFAULT_STOPWORDS)


class BrokenService:
    def health(self):
        raise RuntimeError("boom")


class ServerCase(unittest.TestCase):
    service_factory = staticmethod(build_service)

    def setUp(self) -> None:
        self.server = CatalogHttpServer(("127.0.0.1", 0), self.service_factory(), SilentLogger())
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method: str, target: str) -> Reply:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, target)
        return Reply(connection.getresponse())

    def assert_problem(self, reply: Reply, status: int, error_code: str) -> dict[str, Any]:
        self.assertEqual(reply.status, status)
        self.assertEqual(reply.content_type, PROBLEM)
        body = reply.json()
        self.assertEqual(body["type"], f"urn:block:catalog:error:{error_code}")
        self.assertEqual(body["status"], status)
        self.assertTrue(body["title"])
        self.assertTrue(body["detail"])
        return body


class TestStrictRouting(ServerCase):
    def test_duplicate_and_trailing_slashes_are_not_routes(self) -> None:
        for target in ("//v1//blocks", "/v1/blocks/", "/health/", "/v1//blocks", "/v1/blocks//catalog", "/v1/blocks/catalog/", "/"):
            with self.subTest(target=target):
                self.assert_problem(self.request("GET", target), 404, "route-not-found")

    def test_unknown_query_parameter_is_rejected(self) -> None:
        for target in ("/v1/blocks?q=queue", "/v1/blocks?shape=network-service&limit=1", "/health?verbose=1",
                       "/v1/blocks/catalog?shape=network-service", "/v1/blocks/catalog/contracts/mcp?query=x"):
            with self.subTest(target=target):
                self.assert_problem(self.request("GET", target), 400, "invalid-query")

    def test_repeated_query_parameter_is_rejected(self) -> None:
        self.assert_problem(self.request("GET", "/v1/blocks?locale=en&locale=pt-BR"), 400, "invalid-query")

    def test_unknown_locale_is_unprocessable(self) -> None:
        for target in ("/v1/blocks?locale=fr", "/v1/blocks?locale=", "/v1/blocks/catalog?locale=pt-br",
                       "/v1/blocks/catalog/contracts/mcp?locale=xx"):
            with self.subTest(target=target):
                self.assert_problem(self.request("GET", target), 422, "invalid-locale")

    def test_supported_locales_are_accepted(self) -> None:
        for target in ("/v1/blocks?locale=en", "/v1/blocks?locale=pt-BR", "/v1/blocks/catalog?locale=pt-BR",
                       "/v1/blocks/catalog/contracts/mcp?locale=pt-BR"):
            with self.subTest(target=target):
                self.assertEqual(self.request("GET", target).status, 200)

    def test_unknown_shape_block_and_contract(self) -> None:
        self.assert_problem(self.request("GET", "/v1/blocks?shape=nope"), 422, "invalid-shape")
        self.assert_problem(self.request("GET", "/v1/blocks/nope"), 404, "block-not-found")
        self.assert_problem(self.request("GET", "/v1/blocks/catalog/contracts/nope"), 404, "contract-unavailable")

    def test_service_rejects_unknown_locale(self) -> None:
        service = build_service()
        with self.assertRaises(InvalidLocaleError):
            service.search(locale="fr")
        with self.assertRaises(InvalidLocaleError):
            service.describe("catalog", locale="fr")


class TestMethods(ServerCase):
    def test_head_mirrors_get_without_body(self) -> None:
        for target in ("/health", "/v1/blocks", "/v1/blocks/catalog", "/v1/blocks/nope", "/v1/blocks?locale=fr"):
            with self.subTest(target=target):
                got, head = self.request("GET", target), self.request("HEAD", target)
                self.assertEqual(head.status, got.status)
                self.assertEqual(head.content_type, got.content_type)
                self.assertEqual(head.raw, b"")
                self.assertEqual(int(head.headers["Content-Length"]), len(got.raw))

    def test_other_methods_get_405_with_allow(self) -> None:
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "BREW"):
            for target in ("/health", "/v1/blocks", "/nope"):
                with self.subTest(method=method, target=target):
                    reply = self.request(method, target)
                    body = self.assert_problem(reply, 405, "method-not-allowed")
                    self.assertEqual(reply.headers["Allow"], "GET, HEAD")
                    self.assertIn(method, body["detail"])

    def test_malformed_request_line_gets_a_problem_that_tells_the_truth(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw:
            raw.sendall(b"GET /health HTTP/1.1 surplus\r\n\r\n")
            data = b""
            while chunk := raw.recv(65536):
                data += chunk
        head, _, payload = data.partition(b"\r\n\r\n")
        self.assertIn(b" 400 ", head.split(b"\r\n")[0])
        self.assertIn(PROBLEM.encode(), head)
        body = json.loads(payload)
        self.assertEqual(body["type"], "urn:block:catalog:error:bad-request")
        self.assertNotIn("GET requests only", body["detail"])


class TestInternalErrorAndUnavailable(ServerCase):
    service_factory = staticmethod(BrokenService)

    def test_unexpected_failure_is_a_500_problem_without_internals(self) -> None:
        body = self.assert_problem(self.request("GET", "/health"), 500, "internal-error")
        self.assertNotIn("boom", json.dumps(body))


def _resolve(node: Any) -> Any:
    if isinstance(node, dict):
        if "$ref" in node:
            target: Any = OPENAPI
            for part in node["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            return _resolve(target)
        return {key: _resolve(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve(item) for item in node]
    return node


def _template_for(path: str) -> str:
    for template in OPENAPI["paths"]:
        if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path):
            return template
    raise AssertionError(f"{path} matches no declared path")


class TestOpenApiContract(ServerCase):
    OBSERVATIONS = (
        ("GET", "/health"), ("HEAD", "/health"),
        ("GET", "/v1/blocks"), ("GET", "/v1/blocks?query=discovery&shape=network-service&locale=pt-BR"),
        ("GET", "/v1/blocks?shape=nope"), ("GET", "/v1/blocks?locale=fr"), ("GET", "/v1/blocks?zzz=1"),
        ("HEAD", "/v1/blocks"),
        ("GET", "/v1/blocks/catalog"), ("GET", "/v1/blocks/catalog?locale=pt-BR"), ("GET", "/v1/blocks/nope"),
        ("GET", "/v1/blocks/catalog?locale=fr"), ("GET", "/v1/blocks/catalog?zzz=1"),
        ("GET", "/v1/blocks/catalog/contracts/api"), ("GET", "/v1/blocks/catalog/contracts/nope"),
        ("GET", "/v1/blocks/nope/contracts/api"), ("GET", "/v1/blocks/catalog/contracts/mcp?locale=fr"),
        ("GET", "/v1/blocks/catalog/contracts/mcp?zzz=1"), ("GET", "/health?zzz=1"),
    ) + tuple(
        (method, path)
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS")
        for path in ("/health", "/v1/blocks", "/v1/blocks/catalog", "/v1/blocks/catalog/contracts/mcp")
    )

    def _declared_response(self, method: str, path: str, status: int) -> dict[str, Any]:
        item = OPENAPI["paths"][_template_for(path)]
        self.assertIn(method.lower(), item, f"{method} {path} is not a declared operation")
        responses = item[method.lower()]["responses"]
        self.assertIn(str(status), responses, f"{method} {path} returned undeclared status {status}")
        return _resolve(responses[str(status)])

    def test_document_shape(self) -> None:
        self.assertRegex(OPENAPI["openapi"], r"^3\.1\.\d+$")
        problem = OPENAPI["components"]["schemas"]["Problem"]
        self.assertEqual(sorted(problem["required"]), ["detail", "status", "title", "type"])
        for template, item in OPENAPI["paths"].items():
            declared = {p["name"] for p in _resolve(item.get("parameters", [])) if p["in"] == "path"}
            self.assertEqual(declared, set(re.findall(r"\{([^}]+)\}", template)), template)

    def test_every_observed_response_is_declared_and_valid(self) -> None:
        for method, target in self.OBSERVATIONS:
            with self.subTest(method=method, target=target):
                reply = self.request(method, target)
                declared = self._declared_response(method, target.partition("?")[0], reply.status)
                self.assertIn(reply.content_type, declared["content"])
                for header in declared.get("headers", {}):
                    self.assertIn(header, reply.headers)
                if method != "HEAD":
                    schema = declared["content"][reply.content_type]["schema"]
                    self.assertEqual(violations(reply.json(), schema), [])

    def test_every_declared_status_is_reachable(self) -> None:
        observed = set()
        for method, target in self.OBSERVATIONS:
            path = target.partition("?")[0]
            observed.add((_template_for(path), method.lower(), str(self.request(method, target).status)))
        untested = {"500", "503"}
        for template, item in OPENAPI["paths"].items():
            for method in ("get", "post", "put", "patch", "delete", "options"):
                for status in item.get(method, {}).get("responses", {}):
                    if status not in untested:
                        self.assertIn((template, method, status), observed)

    def test_query_parameters_accepted_by_the_server_are_the_declared_ones(self) -> None:
        for template, item in OPENAPI["paths"].items():
            declared = {p["name"] for p in _resolve(item["get"].get("parameters", [])) if p["in"] == "query"}
            path = template.replace("{name}", "catalog").replace("{contract}", "mcp")
            for name in ("query", "shape", "locale", "q"):
                value = {"shape": "network-service", "locale": "en"}.get(name, "x")
                status = self.request("GET", f"{path}?{name}={value}").status
                with self.subTest(template=template, name=name):
                    self.assertEqual(status != 400, name in declared)


class TestDescriptorOfTheWrongShapeIsNotServed(ServerCase):
    """A descriptor that breaks block.schema.json must not reach a response, which would break openapi.json."""

    WRONG = {
        "titlenum": {"title": 7, "keywords": 5, "surprise": 1},
        "purposenull": {"purpose": None},
        "keywordsmixed": {"keywords": ["a", 5, None]},
        "whenobject": {"when_to_use": {"text": "x"}},
        "versionnumber": {"version": 1.0},
        "i18nlist": {"i18n": []},
        "i18ntitle": {"i18n": {"pt-BR": {"title": 5, "purpose": "Finalidade", "keywords": ["bloco"]}}},
    }

    def service_factory(self) -> CatalogService:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        shutil.copytree(ROOTS["blocks"] / "catalog", root / "catalog")
        good = json.loads((root / "catalog" / "block.json").read_text(encoding="utf-8"))
        for name, changes in self.WRONG.items():
            (root / name).mkdir()
            text = json.dumps({**good, "name": name, **changes}, ensure_ascii=False)
            (root / name / "block.json").write_text(text, encoding="utf-8")
        strategy = WeightedFieldsSearchStrategy({"name": 4.0, "keywords": 3.0, "title": 2.0, "purpose": 1.0})
        return CatalogService(FilesystemCatalogRepository((root,)), strategy, stopwords=DEFAULT_STOPWORDS)

    def test_health_is_degraded_and_names_each_rejected_descriptor(self) -> None:
        reply = self.request("GET", "/health")
        body = reply.json()
        self.assertEqual((reply.status, body["status"]), (200, "degraded"))
        rejected = {Path(item["file"]).parent.name: item["reason"] for item in body["rejected"]}
        self.assertEqual(set(rejected), set(self.WRONG))
        for name, changes in self.WRONG.items():
            with self.subTest(name):
                self.assertIn(next(iter(changes)), rejected[name])

    def test_every_listing_validates_against_the_declared_schema(self) -> None:
        for target in ("/v1/blocks", "/v1/blocks?locale=pt-BR", "/v1/blocks?query=catalog"):
            with self.subTest(target=target):
                reply = self.request("GET", target)
                declared = _resolve(OPENAPI["paths"]["/v1/blocks"]["get"]["responses"]["200"])
                self.assertEqual(violations(reply.json(), declared["content"]["application/json"]["schema"]), [])
                self.assertEqual([item["name"] for item in reply.json()["blocks"]], ["catalog"])

    def test_rejected_descriptor_is_not_found(self) -> None:
        for name in self.WRONG:
            with self.subTest(name):
                self.assert_problem(self.request("GET", f"/v1/blocks/{name}"), 404, "block-not-found")


class TestHealthUnavailableContract(ServerCase):
    @staticmethod
    def service_factory() -> CatalogService:
        strategy = WeightedFieldsSearchStrategy({"name": 1.0})
        return CatalogService(FilesystemCatalogRepository((ROOTS["empty"],)), strategy)

    def test_health_503_keeps_the_health_shape(self) -> None:
        reply = self.request("GET", "/health")
        self.assertEqual(reply.status, 503)
        self.assertEqual(reply.content_type, "application/json")
        declared = _resolve(OPENAPI["paths"]["/health"]["get"]["responses"]["503"])
        self.assertEqual(violations(reply.json(), declared["content"]["application/json"]["schema"]), [])
        self.assertEqual(reply.json()["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
