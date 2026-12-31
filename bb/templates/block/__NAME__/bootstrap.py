"""Composition root of __NAME__: the only place that wires adapters to the application."""

from __future__ import annotations

from typing import Any

from __NAME__.adapters.inbound.http_server import BlockHttpServer
from __NAME__.application.health_service import HealthService


def build_server(config: dict[str, Any]) -> BlockHttpServer:
    return BlockHttpServer((config["host"], config["port"]), HealthService())
