"""Typed configuration models for idempotency."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class StorageConfig:
    backend: str = "sqlite"
    sqlite_filename: str = "keys.sqlite"
    sqlite_timeout_seconds: float = 1.0
    dynamodb_table_name: str = ""
    dynamodb_region: str = "us-east-1"
    dynamodb_endpoint_url: str | None = None
    dynamodb_hash_key_name: str = "key"
    dynamodb_ttl_attribute_name: str = "expires_at"
    local_emulator: bool = False


@dataclass(frozen=True)
class KeyPolicyConfig:
    pattern: str = r"^[A-Za-z0-9._:-]+$"
    max_length: int = 200
    namespace_prefix: str = ""


@dataclass(frozen=True)
class TtlPolicyConfig:
    default_lease_seconds: float = 60.0
    min_lease_seconds: float = 0.1
    max_lease_seconds: float = 3600.0
    default_retention_seconds: float = 86400.0
    min_retention_seconds: float = 1.0
    max_retention_seconds: float = 2592000.0


@dataclass(frozen=True)
class HttpConfig:
    host: str = "127.0.0.1"
    port: int = 8120
    max_body_bytes: int = 4096
    request_timeout_seconds: float = 30.0


@dataclass(frozen=True)
class ObservabilityConfig:
    key_hash_algorithm: str = "sha256"


@dataclass(frozen=True)
class IdempotencyConfig:
    data_dir: str = "local-data"
    storage: StorageConfig = field(default_factory=StorageConfig)
    key_policy: KeyPolicyConfig = field(default_factory=KeyPolicyConfig)
    ttl_policy: TtlPolicyConfig = field(default_factory=TtlPolicyConfig)
    http: HttpConfig = field(default_factory=HttpConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)
