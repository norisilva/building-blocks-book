"""Regression tests for the second hostile audit (regex cost, HTTP edges, SQLite wait, health body)."""

from __future__ import annotations

import http.client
import json
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.adapters.outbound.memory_store import InMemoryKeyRepository
from idempotency.adapters.outbound.sqlite_store import SqliteKeyRepository
from idempotency.application.service import IdempotencyService
from idempotency.config.loader import ConfigurationError, validate_config
from idempotency.config.regex_safety import UnsafePatternError, ensure_safe_pattern
from idempotency.domain.errors import InvalidKeyError, StorageUnavailableError
from idempotency.domain.policies import KeyPolicy, TtlPolicy

BLOCK_DIR = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((BLOCK_DIR / "contracts" / "openapi.json").read_text(encoding="utf-8"))
ALL_METHODS = ("get", "put", "post", "delete", "patch", "options", "head", "trace")
SLOW_TAIL = "(?=(?:[ab][ab]){170})"


def _match_seconds(pattern: str, key: str) -> float:
    policy = KeyPolicy(pattern=pattern, max_length=1024)
    started = time.perf_counter()
    try:
        policy.validate_and_qualify(key)
    except InvalidKeyError:
        pass
    return time.perf_counter() - started


class TestPatternCostBudget(unittest.TestCase):
    def test_patterns_that_were_accepted_and_slow_are_rejected_or_fast(self) -> None:
        cases = (
            ("^[ab]*[ab]*" + SLOW_TAIL * 11 + "c$", "ab" * 512),
            ("^[ab]*[ab]*" + SLOW_TAIL * 3 + "c$", "ab" * 512),
            ("^[ab]*[ab]*(?:[ab][ab]){170}c$", "ab" * 512),
            ("^.*.*(?:..){170}c$", "ab" * 512),
            ("^[ab]*(?:[ab]{0,2}){1}" + "(?=[ab]{1000})" * 12 + "c$", "ab" * 512),
        )
        for pattern, key in cases:
            with self.subTest(pattern=pattern[:40]):
                try:
                    validate_config({"key_policy": {"pattern": pattern, "max_length": 1024}})
                except ConfigurationError:
                    continue
                self.assertLess(_match_seconds(pattern, key), 0.5)

    def test_accepted_patterns_near_the_budget_stay_fast_on_the_longest_key(self) -> None:
        cases = (
            ("^[a-z]*[0-9]$", "a" * 1024),
            ("^[a-z]*[0-9][0-9]$", "a" * 1024),
            ("^[a-z]{0,30}[a-z]{0,30}[0-9]$", "a" * 1024),
            ("^(?:[a-z]{2}){512}[0-9]$", "a" * 1024),
            ("(?i)^[a-z]*[0-9]$", "A" * 1024),
        )
        for pattern, key in cases:
            with self.subTest(pattern=pattern):
                validate_config({"key_policy": {"pattern": pattern, "max_length": 1024}})
                self.assertLess(_match_seconds(pattern, key), 0.5)

    def test_inline_comment_and_verbose_flag_are_rejected_outright(self) -> None:
        for pattern in ("^[a-z]+(?#tenant)$", "(?x)^[a-z]+$", "(?x:^[a-z]+)$", "(?ix)^[a-z]+$", "(?i-x:a)(?x:b)"):
            with self.subTest(pattern=pattern):
                with self.assertRaises(UnsafePatternError):
                    ensure_safe_pattern(pattern)

    def test_text_that_only_looks_like_a_rejected_construct_is_accepted(self) -> None:
        for pattern in (r"^C:\\1data$", r"^[(\?#x)]{1,9}$", r"^\(\?#[a-z]{1,9}$", r"^[]\\1(?x)]{1,9}$"):
            with self.subTest(pattern=pattern):
                ensure_safe_pattern(pattern)

    def test_a_pattern_the_analysis_cannot_handle_is_a_configuration_error(self) -> None:
        for pattern in ("^a{99999999999999999999}$", "a(?i)b", "^(?P<n>a)(?P<n>b)$", "^\\N{NOPE}$"):
            with self.subTest(pattern=pattern[:30]):
                with self.assertRaises(ConfigurationError):
                    validate_config({"key_policy": {"pattern": pattern}})

    def test_documented_rewrites_are_accepted_with_the_default_max_length(self) -> None:
        rewrites = {
            r"^[a-z]+-[a-z]+-[0-9]+$": r"^[a-z]{1,20}-[a-z]{1,20}-[0-9]{1,12}$",
            r"^\w+@\w+\.\w+$": r"^\w{1,24}@\w{1,24}\.\w{2,12}$",
            r"^[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*$": r"^[A-Za-z0-9._:-]+$",
        }
        for refused, rewrite in rewrites.items():
            with self.subTest(pattern=refused):
                with self.assertRaises(ConfigurationError) as caught:
                    validate_config({"key_policy": {"pattern": refused}})
                self.assertRegex(str(caught.exception), "bound each quantifier|exact count")
                validate_config({"key_policy": {"pattern": rewrite}})
                for name in ("README.md", "README.pt-BR.md"):
                    text = (BLOCK_DIR / name).read_text(encoding="utf-8")
                    self.assertIn(f"`{refused}`", text, name)
                    self.assertIn(f"`{rewrite}`", text, name)

    def test_docs_do_not_promise_a_guarantee(self) -> None:
        for name, phrase in (
            ("README.md", "trusted input"),
            ("SPEC.md", "trusted input"),
            ("README.pt-BR.md", "entrada confiável"),
            ("SPEC.pt-BR.md", "entrada confiável"),
        ):
            text = (BLOCK_DIR / name).read_text(encoding="utf-8")
            self.assertIn(phrase, text, name)
            self.assertNotIn("few hundredths of a second", text, name)
            self.assertNotIn("centésimos de segundo", text, name)


class HttpCase(unittest.TestCase):
    repository_factory = InMemoryKeyRepository

    def setUp(self) -> None:
        self.records: list[tuple[str, str, dict]] = []
        logger = type("Logger", (), {"log": lambda _self, level, message, **fields: self.records.append((level, message, fields))})()
        service = IdempotencyService(self.repository_factory(), KeyPolicy(), TtlPolicy(), logger)
        self.server = IdempotencyHttpServer(("127.0.0.1", 0), service, logger)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def call(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        raw = response.read()
        return response, (json.loads(raw) if raw else None)

    def raw(self, request: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request)
            chunks = []
            while chunk := sock.recv(65536):
                chunks.append(chunk)
        return b"".join(chunks)


class UnavailableRepository:
    def check_health(self) -> None:
        raise StorageUnavailableError("down")


class TestHealthBody(HttpCase):
    def test_ready_and_storage_dependency_when_storage_answers(self) -> None:
        response, body = self.call("GET", "/health")
        self.assertEqual((response.status, body["ready"], body["dependencies"]), (200, True, {"storage": "ok"}))


class TestHealthBodyDuringOutage(HttpCase):
    repository_factory = UnavailableRepository

    def test_not_ready_and_the_failing_dependency_is_named(self) -> None:
        response, body = self.call("GET", "/health")
        self.assertEqual(
            (response.status, body["status"], body["ready"], body["dependencies"]),
            (503, "unavailable", False, {"storage": "unavailable"}),
        )

    def test_contract_names_the_storage_dependency(self) -> None:
        dependencies = CONTRACT["components"]["schemas"]["Health"]["properties"]["dependencies"]
        self.assertEqual(dependencies["required"], ["storage"])
        self.assertEqual(dependencies["properties"]["storage"]["enum"], ["ok", "unavailable"])


class TestRequestFraming(HttpCase):
    def test_conflicting_content_length_is_malformed(self) -> None:
        answer = self.raw(
            b"PUT /v1/keys/order-1 HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nContent-Length: 3\r\n\r\n{} "
        )
        self.assertIn(b" 400 ", answer.split(b"\r\n", 1)[0])
        self.assertIn(b"malformed-body", answer)

    def test_repeated_identical_content_length_is_malformed_too(self) -> None:
        answer = self.raw(b"PUT /v1/keys/order-2 HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}")
        self.assertIn(b" 400 ", answer.split(b"\r\n", 1)[0])

    def test_content_type_is_not_inspected_and_the_docs_say_so(self) -> None:
        response, _ = self.call("PUT", "/v1/keys/order-3", b"{}", {"Content-Type": "text/plain"})
        self.assertEqual(response.status, 201)
        self.assertIn("`Content-Type` is not inspected", (BLOCK_DIR / "SPEC.md").read_text(encoding="utf-8"))
        self.assertIn("`Content-Type` não é examinado", (BLOCK_DIR / "SPEC.pt-BR.md").read_text(encoding="utf-8"))
        self.assertIn("Content-Type is not inspected", CONTRACT["info"]["description"])


class TestClientDisconnect(HttpCase):
    def test_a_client_that_gives_up_is_not_logged_as_an_error(self) -> None:
        for kind in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError):
            try:
                raise kind("gone")
            except kind:
                self.server.handle_error(None, ("127.0.0.1", 1))
        self.assertEqual([(level, message) for level, message, _ in self.records], [("info", "client disconnected")] * 4)

    def test_a_defect_is_still_logged_as_an_error(self) -> None:
        try:
            raise KeyError("defect")
        except KeyError:
            self.server.handle_error(None, ("127.0.0.1", 1))
        self.assertEqual(self.records[0][:2], ("error", "http handler error"))


class TestUndeclaredMethodsAreInTheContract(HttpCase):
    def test_every_path_declares_every_method(self) -> None:
        for template, item in CONTRACT["paths"].items():
            for method in ALL_METHODS:
                with self.subTest(operation=f"{method} {template}"):
                    self.assertIn(method, item)
                    responses = item[method]["responses"]
                    if set(responses) & {"200", "201", "204"}:
                        continue
                    self.assertIn("405", responses)
                    self.assertIn("Allow", CONTRACT["components"]["responses"][responses["405"]["$ref"].rsplit("/", 1)[1]]["headers"])

    def test_the_allow_header_lists_the_methods_that_have_a_success_response(self) -> None:
        for path, template in (("/health", "/health"), ("/v1/keys/k1", "/v1/keys/{key}"), ("/v1/keys/k1/completion", "/v1/keys/{key}/completion")):
            working = [
                method.upper()
                for method in ALL_METHODS
                if set(CONTRACT["paths"][template][method]["responses"]) & {"200", "201", "204"}
            ]
            response, body = self.call("PATCH", path, b"{}")
            self.assertEqual((response.status, body["type"]), (405, "urn:block:idempotency:error:method-not-allowed"))
            self.assertCountEqual(response.headers["Allow"].split(", "), working)


class TestSpecDescribesBodyProblems(unittest.TestCase):
    def test_non_object_json_is_invalid_body_in_both_specs(self) -> None:
        for name, wrong, right in (
            ("SPEC.md", "| `malformed-body` | 400 | The body is not a JSON object |", "is JSON but not an object"),
            ("SPEC.pt-BR.md", "| `malformed-body` | 400 | O corpo não é um objeto JSON |", "é JSON mas não é um objeto"),
        ):
            text = (BLOCK_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn(wrong, text, name)
            row = next(line for line in text.splitlines() if line.startswith("| `invalid-body` | 422 |"))
            self.assertIn(right, row, name)


class TestLockedSqliteFile(unittest.TestCase):
    def test_a_file_locked_by_another_connection_fails_within_the_configured_wait(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keys.sqlite"
            repository = SqliteKeyRepository(path, timeout_seconds=0.5)
            blocker = sqlite3.connect(path, isolation_level=None)
            try:
                blocker.execute("BEGIN EXCLUSIVE")
                for call in (lambda: repository.get("k"), repository.check_health, lambda: repository.reserve("k", 1.0, 1.0)):
                    started = time.monotonic()
                    with self.assertRaises(StorageUnavailableError):
                        call()
                    elapsed = time.monotonic() - started
                    self.assertGreater(elapsed, 0.35)
                    self.assertLess(elapsed, 0.75)
                blocker.execute("ROLLBACK")
                self.assertTrue(repository.reserve("k", 1.0, 1.0).created)
            finally:
                blocker.close()


if __name__ == "__main__":
    unittest.main()
