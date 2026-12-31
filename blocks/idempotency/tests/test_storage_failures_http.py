"""How storage failures of any kind reach HTTP callers and the operator log."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.application.service import IdempotencyService
from idempotency.domain.errors import StorageConfigurationError, StorageUnavailableError
from idempotency.domain.policies import KeyPolicy, TtlPolicy

PROBLEM_TYPE = "urn:block:idempotency:error:storage-unavailable"


class RecordingLogger:
    def __init__(self) -> None:
        self.entries: list[tuple[str, str, dict]] = []

    def log(self, level: str, message: str, **fields: object) -> None:
        self.entries.append((level, message, fields))


class FailingRepository:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def _fail(self, *_args: object) -> None:
        raise self._error

    reserve = complete = release = get = check_health = _fail


class TestStorageFailuresOverHttp(unittest.TestCase):
    def _serve(self, error: Exception) -> str:
        self.logger = RecordingLogger()
        service = IdempotencyService(FailingRepository(error), KeyPolicy(), TtlPolicy(), self.logger)
        server = IdempotencyHttpServer(("127.0.0.1", 0), service, self.logger)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def _call(self, method: str, url: str) -> tuple[int, dict, str]:
        request = urllib.request.Request(url, data=b"{}" if method == "PUT" else None, method=method)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read()), response.headers["Content-Type"]
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read()), err.headers["Content-Type"]

    def test_both_storage_errors_answer_503_with_the_same_problem_type(self) -> None:
        for error in (StorageUnavailableError("throttled"), StorageConfigurationError("access denied")):
            with self.subTest(error=type(error).__name__):
                base_url = self._serve(error)
                for method in ("PUT", "GET"):
                    status, problem, content_type = self._call(method, f"{base_url}/v1/keys/order-1")
                    self.assertEqual(status, 503)
                    self.assertEqual(content_type, "application/problem+json")
                    self.assertEqual(problem["type"], PROBLEM_TYPE)

    def test_configuration_error_is_logged_with_its_own_reason(self) -> None:
        base_url = self._serve(StorageConfigurationError("access denied"))
        self._call("GET", f"{base_url}/v1/keys/order-1")
        errors = [fields for level, _, fields in self.logger.entries if level == "error"]
        self.assertEqual(errors, [{"reason": "storage-configuration", "detail": "access denied"}])

    def test_health_is_unavailable_for_a_configuration_error(self) -> None:
        base_url = self._serve(StorageConfigurationError("access denied"))
        status, health, _ = self._call("GET", f"{base_url}/health")
        self.assertEqual(status, 503)
        self.assertEqual(health["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
