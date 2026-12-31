"""Contract test: drives the real HTTP server and checks it against contracts/health.openapi.json."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from __NAME__.bootstrap import build_server

CONTRACT = json.loads((Path(__file__).resolve().parents[1] / "contracts/health.openapi.json").read_text(encoding="utf-8"))
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _call(url: str, method: str = "GET") -> tuple[int, dict[str, str], dict]:
    request = urllib.request.Request(url, method=method)
    try:
        with _OPENER.open(request, timeout=5) as response:
            return response.status, dict(response.headers), json.loads(response.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, dict(error.headers), json.loads(error.read())


class TestHealthContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = build_server({"host": "127.0.0.1", "port": 0})
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def test_health_matches_the_declared_schema(self) -> None:
        status, headers, body = _call(f"{self.base}/health")
        declared = CONTRACT["paths"]["/health"]["get"]["responses"]
        schema = CONTRACT["components"]["schemas"]["Health"]
        self.assertIn(str(status), declared)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(set(body), set(schema["required"]))
        self.assertIn(body["status"], schema["properties"]["status"]["enum"])
        self.assertIs(body["ready"], True)

    def test_unsupported_method_gets_405_with_allow_and_a_problem_body(self) -> None:
        status, headers, body = _call(f"{self.base}/health", "POST")
        self.assertIn(str(status), CONTRACT["paths"]["/health"]["get"]["responses"])
        self.assertEqual((status, headers["Allow"]), (405, "GET"))
        self.assertEqual(headers["Content-Type"], "application/problem+json")
        self.assertEqual(set(body), set(CONTRACT["components"]["schemas"]["Problem"]["required"]))

    def test_unknown_route_gets_a_404_problem(self) -> None:
        status, headers, body = _call(f"{self.base}/nope")
        self.assertEqual((status, body["status"]), (404, 404))
        self.assertEqual(headers["Content-Type"], "application/problem+json")


if __name__ == "__main__":
    unittest.main()
