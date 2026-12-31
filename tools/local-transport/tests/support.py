"""Shared fixtures for the local-transport test suites."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from local_transport.server import TransportServer
from local_transport.store import LocalTransportStore

SUBSCRIPTION = "/v1/topics/orders.a/subscriptions/sub-a"
MESSAGES = "/v1/topics/orders.a/messages"


def sample_event(event_id: str = "evt-1", **attributes: Any) -> dict:
    event = {
        "specversion": "1.0",
        "id": event_id,
        "source": "urn:system:channel-a",
        "type": "example.order.received.v1",
        "time": "2030-01-15T12:00:00Z",
        "datacontenttype": "application/json",
        "data": {"order_id": event_id, "amount_cents": 1000},
    }
    event.update(attributes)
    return event


class HttpServerTestCase(unittest.TestCase):
    """Starts a real server on an ephemeral port backed by a temp SQLite file."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "transport.sqlite"
        self.store = LocalTransportStore(self.db_path)
        self.server = TransportServer(("127.0.0.1", 0), self.store)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any, dict[str, str]]:
        """Returns (status, parsed JSON body or None, headers) without raising on HTTP errors."""
        if body is None or isinstance(body, bytes):
            data = body
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=15) as response:
                return self._unpack(response)
        except urllib.error.HTTPError as error:
            with error:
                return self._unpack(error)

    @staticmethod
    def _unpack(response: Any) -> tuple[int, Any, dict[str, str]]:
        raw = response.read()
        headers = {name.lower(): value for name, value in response.headers.items()}
        return response.status, (json.loads(raw) if raw else None), headers


def problem_code(response: tuple[int, Any, dict[str, str]]) -> tuple[int, str]:
    return response[0], response[1]["type"].rpartition(":")[2]
