"""Composition Root for communication block."""

from __future__ import annotations

from typing import Any

from communication.adapters.inbound.health_server import HealthHttpServer
from communication.adapters.outbound.aws_sqs_transport import AwsSqsSnsTransport
from communication.adapters.outbound.http_transport import HttpEventTransport
from communication.adapters.outbound.observability import JsonStderrLogger
from communication.application.worker import CommunicationWorker
from communication.domain.resilience import ResilienceStateMachine, build_backoff
from communication.domain.templating import MessageTemplate
from communication.ports.outbound import EventTransportPort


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
        )
    return HttpEventTransport(tr["url"], config["subscription"])


def build_app(
    config: dict[str, Any],
    templates: dict[str, MessageTemplate],
    host: str,
    port: int,
) -> tuple[HealthHttpServer, CommunicationWorker, JsonStderrLogger]:
    logger = JsonStderrLogger()
    res = config["resilience"]
    backoff = build_backoff(res["backoff_strategy"], res["initial_pause_seconds"], res["max_pause_seconds"])
    versions = {name: tpl.version for name, tpl in templates.items()}
    state = ResilienceStateMachine(backoff, versions, single_read_on_recovery=res["single_read_on_recovery"])
    transport = build_transport(config)
    worker = CommunicationWorker(config, templates, transport, state, logger)
    server = HealthHttpServer((host, port), state)
    return server, worker, logger
