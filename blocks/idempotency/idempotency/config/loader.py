"""Schema-aligned configuration loader with safe Golden Path defaults and env precedence.

Every rule enforced here on the configuration file that JSON Schema can express is also
declared in contracts/config.schema.json; tests/test_config_strictness.py keeps both in
agreement. Three rules stay here alone: a minimum above its maximum, a default outside the
configured range and the safety analysis of key_policy.pattern. An environment variable can
supply a value the schema requires in the file, and never excuses a malformed file value.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from idempotency.config.models import (
    HttpConfig,
    IdempotencyConfig,
    KeyPolicyConfig,
    ObservabilityConfig,
    StorageConfig,
    TtlPolicyConfig,
)
from idempotency.config.regex_safety import (
    MAX_INPUT_LENGTH,
    MAX_PATTERN_LENGTH,
    UnsafePatternError,
    ensure_safe_pattern,
)

ALLOWED_BACKENDS = ("sqlite", "memory", "dynamodb")
ALLOWED_HASH_ALGORITHMS = ("sha256", "sha512", "blake2b")
SECTION_FIELDS = {
    "storage": {
        "backend",
        "sqlite_filename",
        "sqlite_timeout_seconds",
        "dynamodb_table_name",
        "dynamodb_region",
        "dynamodb_endpoint_url",
        "dynamodb_hash_key_name",
        "dynamodb_ttl_attribute_name",
        "local_emulator",
    },
    "key_policy": {"pattern", "max_length", "namespace_prefix"},
    "ttl_policy": {
        "default_lease_seconds",
        "min_lease_seconds",
        "max_lease_seconds",
        "default_retention_seconds",
        "min_retention_seconds",
        "max_retention_seconds",
    },
    "http": {"host", "port", "max_body_bytes", "request_timeout_seconds"},
    "observability": {"key_hash_algorithm"},
}

# Text patterns, identical to the "pattern" keywords of contracts/config.schema.json.
BARE_FILE_NAME = r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$"
TABLE_NAME = r"^[A-Za-z0-9_.-]{3,255}$"
REGION = r"^[a-z0-9-]{1,32}$"
ENDPOINT_URL = r"^https?://[A-Za-z0-9.\[\]:-]{1,255}(/[A-Za-z0-9._~/-]{0,255})?$"
ATTRIBUTE_NAME = r"^[A-Za-z_][A-Za-z0-9_.-]{0,254}$"
NAMESPACE_PREFIX = r"^[A-Za-z0-9._:/-]{0,128}$"
HOST = r"^[A-Za-z0-9.:\[\]-]{1,255}$"
MAX_PORT_DIGITS = 5


class ConfigurationError(Exception):
    """Raised when configuration file or environment variables are invalid."""


def load_config(config_path: str | Path | None, env: Mapping[str, str]) -> IdempotencyConfig:
    resolved_path = config_path or env.get("IDEMPOTENCY_CONFIG")
    raw = _read_config_file(resolved_path) if resolved_path else {}
    return validate_config(raw, env)


def _read_config_file(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigurationError(f"config file unreadable {type(exc).__name__}") from exc


def validate_config(raw: Any, env: Mapping[str, str] | None = None) -> IdempotencyConfig:
    env = env or {}
    root = _expect_dict(raw, "config root")
    _reject_unknown(root, set(SECTION_FIELDS), "configuration")
    sections = {name: _section(root, name) for name in SECTION_FIELDS}
    return IdempotencyConfig(
        data_dir=_expect_str(env.get("IDEMPOTENCY_DATA", "local-data"), "IDEMPOTENCY_DATA"),
        storage=_storage(sections["storage"], env),
        key_policy=_key_policy(sections["key_policy"]),
        ttl_policy=_ttl_policy(sections["ttl_policy"]),
        http=_http(sections["http"], env),
        observability=_observability(sections["observability"]),
    )


def _section(root: dict[str, Any], name: str) -> dict[str, Any]:
    section = _expect_dict(root.get(name, {}), name)
    _reject_unknown(section, SECTION_FIELDS[name], name)
    return section


def _storage(raw: dict[str, Any], env: Mapping[str, str]) -> StorageConfig:
    backend = env.get("IDEMPOTENCY_STORAGE_BACKEND", raw.get("backend", "sqlite"))
    _expect_choice(backend, "storage.backend", ALLOWED_BACKENDS)
    table_name = _table_name(raw, env, backend)
    endpoint_url = env.get("AWS_ENDPOINT_URL", raw.get("dynamodb_endpoint_url"))
    if endpoint_url is not None:
        _expect_text(endpoint_url, "storage.dynamodb_endpoint_url", ENDPOINT_URL)
    hash_key_name = _expect_text(raw.get("dynamodb_hash_key_name", "key"), "storage.dynamodb_hash_key_name", ATTRIBUTE_NAME)
    ttl_attribute_name = _expect_text(
        raw.get("dynamodb_ttl_attribute_name", "expires_at"), "storage.dynamodb_ttl_attribute_name", ATTRIBUTE_NAME
    )
    if hash_key_name == ttl_attribute_name:
        raise ConfigurationError("storage.dynamodb_hash_key_name must differ from storage.dynamodb_ttl_attribute_name")
    local_emulator = _expect_bool(raw.get("local_emulator", False), "storage.local_emulator")
    if local_emulator and endpoint_url is None:
        raise ConfigurationError("storage.local_emulator requires storage.dynamodb_endpoint_url or AWS_ENDPOINT_URL")
    return StorageConfig(
        backend=backend,
        sqlite_filename=_expect_text(raw.get("sqlite_filename", "keys.sqlite"), "storage.sqlite_filename", BARE_FILE_NAME),
        sqlite_timeout_seconds=_expect_number(
            raw.get("sqlite_timeout_seconds", 1.0), "storage.sqlite_timeout_seconds", 0.05, 60.0
        ),
        dynamodb_table_name=table_name,
        dynamodb_region=_expect_text(
            env.get("AWS_REGION", raw.get("dynamodb_region", "us-east-1")), "storage.dynamodb_region", REGION
        ),
        dynamodb_endpoint_url=endpoint_url,
        dynamodb_hash_key_name=hash_key_name,
        dynamodb_ttl_attribute_name=ttl_attribute_name,
        local_emulator=local_emulator,
    )


def _table_name(raw: dict[str, Any], env: Mapping[str, str], backend: str) -> str:
    if "dynamodb_table_name" in raw:
        _expect_text(raw["dynamodb_table_name"], "storage.dynamodb_table_name", TABLE_NAME)
    table_name = env.get("IDEMPOTENCY_DYNAMODB_TABLE", raw.get("dynamodb_table_name", ""))
    if table_name:
        return _expect_text(table_name, "storage.dynamodb_table_name", TABLE_NAME)
    if backend == "dynamodb":
        raise ConfigurationError("storage.dynamodb_table_name is required when storage.backend is dynamodb")
    return ""


def _key_policy(raw: dict[str, Any]) -> KeyPolicyConfig:
    defaults = KeyPolicyConfig()
    pattern = _expect_str(raw.get("pattern", defaults.pattern), "key_policy.pattern")
    max_length = _expect_integer(raw.get("max_length", defaults.max_length), "key_policy.max_length", 1, MAX_INPUT_LENGTH)
    try:
        ensure_safe_pattern(pattern, max_length)
    except UnsafePatternError as exc:
        raise ConfigurationError(f"key_policy.pattern rejected, {exc}") from exc
    return KeyPolicyConfig(
        pattern=pattern,
        max_length=max_length,
        namespace_prefix=_expect_text(
            raw.get("namespace_prefix", defaults.namespace_prefix), "key_policy.namespace_prefix", NAMESPACE_PREFIX
        ),
    )


def _ttl_policy(raw: dict[str, Any]) -> TtlPolicyConfig:
    def bounded(name: str, default: float, minimum: float, maximum: float) -> float:
        return _expect_number(raw.get(name, default), f"ttl_policy.{name}", minimum, maximum)

    min_lease = bounded("min_lease_seconds", 0.1, 0.01, 3600.0)
    max_lease = bounded("max_lease_seconds", 3600.0, 0.1, 86400.0)
    min_retention = bounded("min_retention_seconds", 1.0, 0.1, 2592000.0)
    max_retention = bounded("max_retention_seconds", 2592000.0, 1.0, 31536000.0)
    _expect_ordered(min_lease, max_lease, "ttl_policy.min_lease_seconds", "ttl_policy.max_lease_seconds")
    _expect_ordered(min_retention, max_retention, "ttl_policy.min_retention_seconds", "ttl_policy.max_retention_seconds")
    return TtlPolicyConfig(
        default_lease_seconds=bounded("default_lease_seconds", 60.0, min_lease, max_lease),
        min_lease_seconds=min_lease,
        max_lease_seconds=max_lease,
        default_retention_seconds=bounded("default_retention_seconds", 86400.0, min_retention, max_retention),
        min_retention_seconds=min_retention,
        max_retention_seconds=max_retention,
    )


def _http(raw: dict[str, Any], env: Mapping[str, str]) -> HttpConfig:
    if "IDEMPOTENCY_PORT" in env:
        port = _parse_env_port(env["IDEMPOTENCY_PORT"])
    else:
        port = _expect_integer(raw.get("port", 8120), "http.port", 0, 65535)
    return HttpConfig(
        host=_expect_text(env.get("IDEMPOTENCY_HOST", raw.get("host", "127.0.0.1")), "http.host", HOST),
        port=port,
        max_body_bytes=_expect_integer(raw.get("max_body_bytes", 4096), "http.max_body_bytes", 128, 1_048_576),
        request_timeout_seconds=_expect_number(
            raw.get("request_timeout_seconds", 30.0), "http.request_timeout_seconds", 1.0, 300.0
        ),
    )


def _observability(raw: dict[str, Any]) -> ObservabilityConfig:
    algorithm = raw.get("key_hash_algorithm", "sha256")
    _expect_choice(algorithm, "observability.key_hash_algorithm", ALLOWED_HASH_ALGORITHMS)
    return ObservabilityConfig(key_hash_algorithm=algorithm)


def _reject_unknown(value: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(str(name) for name in set(value) - allowed)
    if unknown:
        raise ConfigurationError(f"unknown {where} fields {', '.join(unknown)}")


def _expect_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{field} must be an object")
    return value


def _expect_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigurationError(f"{field} must be true or false")
    return value


def _expect_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_PATTERN_LENGTH:
        raise ConfigurationError(f"{field} must be a non-empty string of at most {MAX_PATTERN_LENGTH} characters")
    return value


def _expect_text(value: Any, field: str, pattern: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ConfigurationError(f"{field} must be a string matching {pattern}")
    return value


def _expect_choice(value: Any, field: str, choices: tuple[str, ...]) -> None:
    if not isinstance(value, str) or value not in choices:
        raise ConfigurationError(f"{field} must be one of {', '.join(choices)}")


def _expect_number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{field} must be a number")
    if not minimum <= value <= maximum:  # also false for NaN and for integers too large for a float
        raise ConfigurationError(f"{field} must be between {minimum} and {maximum}")
    return float(value)


def _expect_integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    number = _expect_number(value, field, minimum, maximum)
    if not number.is_integer():
        raise ConfigurationError(f"{field} must be an integer")
    return int(number)


def _expect_ordered(low: float, high: float, low_field: str, high_field: str) -> None:
    if low > high:
        raise ConfigurationError(f"{low_field} must not be greater than {high_field}")


def _parse_env_port(value: str) -> int:
    if not (value.isascii() and value.isdigit() and len(value) <= MAX_PORT_DIGITS and int(value) <= 65535):
        raise ConfigurationError("IDEMPOTENCY_PORT must be an integer between 0 and 65535 in ASCII digits")
    return int(value)
