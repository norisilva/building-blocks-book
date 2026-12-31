"""Composition Root wiring ingestion worker, state machine, health server, and adapters."""

from __future__ import annotations

from typing import Any

from ingestion.adapters.inbound.health_server import HealthHttpServer
from ingestion.adapters.outbound.aws_sqs_transport import AwsSqsSnsTransport
from ingestion.adapters.outbound.http_adapters import (
    HttpDestinationClient,
    HttpEventTransport,
    HttpIdempotencyClient,
)
from ingestion.adapters.outbound.observability import JsonStderrLogger
from ingestion.application.worker import IngestionWorker
from ingestion.domain.resilience import ResilienceStateMachine, build_backoff_strategy
from ingestion.ports.outbound import EventTransportPort


def build_transport(config: dict[str, Any]) -> EventTransportPort:
    tr = config["transport"]
    if tr["backend"] == "aws_sqs_sns":
        return AwsSqsSnsTransport(
            queue_urls=tr["queue_urls"],
            dlq_urls=tr["dlq_urls"],
            topic_arns=tr["topic_arns"],
            region=tr["aws_region"],
            endpoint_url=tr["aws_endpoint_url"],
            local_emulator=tr["local_emulator"],
            wait_seconds=config["polling"]["wait_seconds"],
        )
    return HttpEventTransport(tr["url"], config["subscription"])


def build_app(config: dict[str, Any], host: str, port: int) -> tuple[HealthHttpServer, IngestionWorker, JsonStderrLogger]:
    logger = JsonStderrLogger()
    res = config["resilience"]
    backoff = build_backoff_strategy(res["backoff_strategy"], res["initial_pause_seconds"], res["max_pause_seconds"])
    state = ResilienceStateMachine(backoff, single_read_on_recovery=res["single_read_on_recovery"])
    transport = build_transport(config)
    dest_cfg = config["destination"]
    destination = HttpDestinationClient(
        url=dest_cfg["url"],
        health_url=dest_cfg["health_url"],
        timeout_seconds=dest_cfg["timeout_seconds"],
        headers=dest_cfg["headers"],
    )
    idem_cfg = config["idempotency"]
    idempotency = (
        HttpIdempotencyClient(
            base_url=idem_cfg["url"],
            lease_seconds=idem_cfg["lease_seconds"],
            retention_seconds=idem_cfg["retention_seconds"],
            timeout_seconds=idem_cfg["timeout_seconds"],
        )
        if idem_cfg
        else None
    )
    worker = IngestionWorker(config, transport, destination, idempotency, state, logger)
    server = HealthHttpServer((host, port), state)
    return server, worker, logger
