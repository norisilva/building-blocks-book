"""The HTTP transport adapter maps broker statuses to the typed port errors."""

from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from communication.adapters.outbound.http_transport import HttpEventTransport
from communication.domain.errors import (
    PermanentTransportError,
    TransportConfigurationError,
    TransportError,
)


class FixedStatusHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(self.server.status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args) -> None:
        return


class TestStatusMapping(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FixedStatusHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.transport = HttpEventTransport(f"http://127.0.0.1:{self.server.server_address[1]}", "sub")

    def publish_error(self, status: int) -> Exception:
        self.server.status = status
        with self.assertRaises(Exception) as caught:
            self.transport.publish("topic", {"id": "1"})
        return caught.exception

    def test_content_rejections_are_permanent(self) -> None:
        for status in (400, 413):
            self.assertIs(type(self.publish_error(status)), PermanentTransportError)

    def test_access_refusals_are_configuration_errors(self) -> None:
        for status in (401, 403):
            self.assertIs(type(self.publish_error(status)), TransportConfigurationError)

    def test_missing_resource_and_server_failures_are_transient(self) -> None:
        for status in (404, 429, 500, 503):
            self.assertIs(type(self.publish_error(status)), TransportError)

    def test_unreachable_broker_is_transient(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        with self.assertRaises(TransportError):
            self.transport.publish("topic", {"id": "1"})


if __name__ == "__main__":
    unittest.main()
