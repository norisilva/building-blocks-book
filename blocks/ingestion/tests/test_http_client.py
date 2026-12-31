"""Total wall-clock deadline tests for the outbound HTTP client."""

from __future__ import annotations

import socket
import threading
import time
import unittest

from ingestion.adapters.outbound.http_client import HttpCallError, request_json

TIMEOUT = 0.4
DRIP_INTERVAL = 0.1
DRIP_BYTES = 60


def read_whole_request(conn: socket.socket) -> None:
    """Reads head and declared body, so closing with unread bytes never resets the connection."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            return
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    lengths = [line.split(b":")[1] for line in head.lower().split(b"\r\n") if line.startswith(b"content-length:")]
    missing = (int(lengths[0]) if lengths else 0) - len(body)
    while missing > 0:
        chunk = conn.recv(missing)
        if not chunk:
            return
        missing -= len(chunk)


class DripServer:
    """Raw socket server that sends a prefix at once and then one byte per interval."""

    def __init__(self, prefix: bytes, drip: bytes) -> None:
        self._prefix = prefix
        self._drip = drip
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}/"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._listener.accept()
        except OSError:
            return
        with conn:
            try:
                read_whole_request(conn)
                conn.sendall(self._prefix)
                for index in range(len(self._drip)):
                    conn.sendall(self._drip[index : index + 1])
                    time.sleep(DRIP_INTERVAL)
            except OSError:
                return

    def close(self) -> None:
        self._listener.close()
        self._thread.join(timeout=DRIP_INTERVAL * DRIP_BYTES + 2)


class TestTotalDeadline(unittest.TestCase):
    def _assert_fails_within_deadline(self, prefix: bytes, drip: bytes) -> None:
        server = DripServer(prefix, drip)
        self.addCleanup(server.close)
        started = time.monotonic()
        with self.assertRaises(HttpCallError):
            request_json("GET", server.url, TIMEOUT)
        self.assertLess(time.monotonic() - started, 3 * TIMEOUT)

    def test_slow_drip_body_with_content_length_hits_total_deadline(self) -> None:
        head = f"HTTP/1.1 200 OK\r\nContent-Length: {DRIP_BYTES}\r\n\r\n".encode("ascii")
        self._assert_fails_within_deadline(head, b" " * DRIP_BYTES)

    def test_slow_drip_body_without_content_length_hits_total_deadline(self) -> None:
        head = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
        self._assert_fails_within_deadline(head, b" " * DRIP_BYTES)

    def test_slow_drip_headers_hit_total_deadline(self) -> None:
        self._assert_fails_within_deadline(b"HTTP/1.1 200 OK\r\n", b"X-Pad: " + b"a" * DRIP_BYTES)

    def test_fast_response_returns_status_body_and_headers(self) -> None:
        body = b'{"ok": true}'
        head = f"HTTP/1.1 200 OK\r\nRetry-After: 3\r\nContent-Length: {len(body)}\r\n\r\n".encode("ascii")
        server = DripServer(head + body, b"")
        self.addCleanup(server.close)
        status, payload, headers = request_json("POST", server.url, 5.0, {"a": 1})
        self.assertEqual((status, payload, headers.get("Retry-After")), (200, {"ok": True}, "3"))

    def test_error_status_is_returned_with_its_body(self) -> None:
        body = b'{"title": "rejected"}'
        head = f"HTTP/1.1 422 Unprocessable Content\r\nContent-Length: {len(body)}\r\n\r\n".encode("ascii")
        server = DripServer(head + body, b"")
        self.addCleanup(server.close)
        status, payload, _ = request_json("GET", server.url, 5.0)
        self.assertEqual((status, payload), (422, {"title": "rejected"}))

    def test_unsupported_url_scheme_is_a_call_error(self) -> None:
        with self.assertRaises(HttpCallError):
            request_json("GET", "ftp://127.0.0.1/x", 1.0)

    def test_connection_refused_is_a_call_error(self) -> None:
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        with self.assertRaises(HttpCallError):
            request_json("GET", f"http://127.0.0.1:{port}/", 1.0)


if __name__ == "__main__":
    unittest.main()
