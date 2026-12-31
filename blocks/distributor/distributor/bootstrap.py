"""Composition Root for distributor block."""

from __future__ import annotations

from typing import Any

from distributor.adapters.inbound.health_server import HealthHttpServer
from distributor.adapters.outbound.aws_sqs_transport import AwsSqsSnsTransport
from distributor.adapters.outbound.http_transport import HttpEventTransport
from distributor.adapters.outbound.observability import JsonStderrLogger
from distributor.application.worker import DistributorWorker
from distributor.domain.resilience import ResilienceStateMachine, build_backoff
from distributor.ports.outbound import EventTransportPort, StructuredLogger


def build_transport(
    config: dict[str, Any], state: ResilienceStateMachine, logger: StructuredLogger
) -> EventTransportPort:
    tr = config["transport"]
    if tr["backend"] == "aws_sqs_sns":

        def count_adapter_rejection(topic: str, reason: str) -> None:
            state.increment("dead_lettered")
            logger.log("error", "permanent rejection", topic=topic, reason=reason)

        return AwsSqsSnsTransport(
            queue_urls=tr["queue_urls"],
            dlq_urls=tr["dlq_urls"],
            topic_arns=tr["topic_arns"],
            region=tr["aws_region"],
            endpoint_url=tr["aws_endpoint_url"],
            local_emulator=tr["local_emulator"],
            on_rejected=count_adapter_rejection,
        )
    return HttpEventTransport(tr["url"], config["subscription"])


def build_app(config: dict[str, Any], host: str, port: int) -> tuple[HealthHttpServer, DistributorWorker, JsonStderrLogger]:
    logger = JsonStderrLogger()
    res = config["resilience"]
    backoff = build_backoff(res["backoff_strategy"], res["initial_pause_seconds"], res["max_pause_seconds"])
    state = ResilienceStateMachine(backoff, single_read_on_recovery=res["single_read_on_recovery"])
    transport = build_transport(config, state, logger)
    worker = DistributorWorker(config, transport, state, logger)
    server = HealthHttpServer((host, port), state)
    return server, worker, logger
