"""Composition Root and Factory wiring idempotency adapters from configuration."""

from __future__ import annotations

from pathlib import Path

from idempotency.adapters.inbound.http_server import IdempotencyHttpServer
from idempotency.adapters.outbound.aws_dynamodb_store import DynamoDbKeyRepository
from idempotency.adapters.outbound.memory_store import InMemoryKeyRepository
from idempotency.adapters.outbound.observability import JsonStderrLogger
from idempotency.adapters.outbound.sqlite_store import SqliteKeyRepository
from idempotency.application.service import IdempotencyService
from idempotency.config.models import IdempotencyConfig
from idempotency.domain.policies import KeyPolicy, TtlPolicy
from idempotency.ports.outbound import KeyRepository


def build_repository(config: IdempotencyConfig) -> KeyRepository:
    backend = config.storage.backend
    if backend == "memory":
        return InMemoryKeyRepository()
    if backend == "dynamodb":
        return DynamoDbKeyRepository(
            table_name=config.storage.dynamodb_table_name,
            region=config.storage.dynamodb_region,
            endpoint_url=config.storage.dynamodb_endpoint_url,
            hash_key_name=config.storage.dynamodb_hash_key_name,
            ttl_attribute_name=config.storage.dynamodb_ttl_attribute_name,
            local_emulator=config.storage.local_emulator,
        )
    db_path = Path(config.data_dir) / config.storage.sqlite_filename
    return SqliteKeyRepository(db_path, timeout_seconds=config.storage.sqlite_timeout_seconds)


def build_server(config: IdempotencyConfig) -> tuple[IdempotencyHttpServer, JsonStderrLogger]:
    logger = JsonStderrLogger()
    repository = build_repository(config)
    key_policy = KeyPolicy(
        pattern=config.key_policy.pattern,
        max_length=config.key_policy.max_length,
        namespace_prefix=config.key_policy.namespace_prefix,
    )
    ttl_policy = TtlPolicy(
        default_lease_seconds=config.ttl_policy.default_lease_seconds,
        min_lease_seconds=config.ttl_policy.min_lease_seconds,
        max_lease_seconds=config.ttl_policy.max_lease_seconds,
        default_retention_seconds=config.ttl_policy.default_retention_seconds,
        min_retention_seconds=config.ttl_policy.min_retention_seconds,
        max_retention_seconds=config.ttl_policy.max_retention_seconds,
    )
    service = IdempotencyService(
        repository=repository,
        key_policy=key_policy,
        ttl_policy=ttl_policy,
        logger=logger,
        hash_algorithm=config.observability.key_hash_algorithm,
    )
    server = IdempotencyHttpServer(
        address=(config.http.host, config.http.port),
        service=service,
        logger=logger,
        max_body_bytes=config.http.max_body_bytes,
        request_timeout_seconds=config.http.request_timeout_seconds,
    )
    return server, logger
