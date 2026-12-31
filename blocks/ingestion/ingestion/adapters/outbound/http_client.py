"""HTTP JSON client with total wall-clock deadline enforcement."""

from __future__ import annotations

import http.client
import json
import socket
import threading
from typing import Any
from urllib.parse import urlsplit

_CONNECTION_TYPES = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}
DEADLINE_EXCEEDED = "response deadline exceeded"


class HttpCallError(Exception):
    """Raised when an HTTP call fails due to network error or timeout."""


def request_json(
    method: str,
    url: str,
    timeout_seconds: float,
    body: Any = None,
    content_type: str = "application/json",
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    """Send one request and read the whole response within ``timeout_seconds`` of wall-clock time.

    Socket timeouts restart on every received byte, so a watchdog aborts the
    connection when the total budget for connect, headers and body runs out.
    Redirects are not followed and proxies from the environment are ignored.
    """
    headers = dict(extra_headers or {})
    data = None
    if body is not None:
        headers["Content-Type"] = content_type
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    connection, target = _open_connection(url, timeout_seconds)
    expired = threading.Event()
    open_sockets: list[socket.socket] = []
    watchdog = threading.Timer(timeout_seconds, _abort, (open_sockets, expired))
    watchdog.daemon = True
    watchdog.start()
    try:
        connection.connect()
        open_sockets.append(connection.sock)
        connection.request(method, target, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise HttpCallError(DEADLINE_EXCEEDED if expired.is_set() else type(exc).__name__) from exc
    finally:
        watchdog.cancel()
        connection.close()
    if expired.is_set():
        raise HttpCallError(DEADLINE_EXCEEDED)
    return response.status, _decode(raw), dict(response.headers)


def _open_connection(url: str, timeout_seconds: float) -> tuple[http.client.HTTPConnection, str]:
    try:
        parts = urlsplit(url)
        connection_type = _CONNECTION_TYPES[parts.scheme]
        connection = connection_type(parts.hostname or "", parts.port, timeout=timeout_seconds)
    except (KeyError, ValueError) as exc:
        raise HttpCallError("unsupported url") from exc
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return connection, target


def _abort(open_sockets: list[socket.socket], expired: threading.Event) -> None:
    """Unblock a pending socket read; a shutdown read looks like end of stream, hence the flag.

    The socket is tracked here because ``http.client`` drops its own reference
    as soon as the response announces ``Connection: close``.
    """
    expired.set()
    for sock in open_sockets:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _decode(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
