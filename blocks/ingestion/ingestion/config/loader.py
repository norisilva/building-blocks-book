"""Schema-aligned configuration loader for ingestion block."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from ingestion.domain.mapper import is_valid_path, validate_mapping_schema
from ingestion.domain.specification import validate_specification

TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
EVENT_TYPE_RE = re.compile(r"^[a-z0-9]+(\.[a-z0-9-]+)+\.v[0-9]+$")
DEFAULT_TRANSPORT_URL = "http://127.0.0.1:8090"
URL_RE = re.compile(r"^https?://[A-Za-z0-9\[][!-~]*$")
REGION_RE = re.compile(r"^[a-z0-9-]{1,32}$")
HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
HEADER_VALUE_RE = re.compile(r"^[\t -~]*$")
AWS_BACKEND = "aws_sqs_sns"
MAX_PORT = 65535
MAX_BATCH_BY_BACKEND = {"http": 100, AWS_BACKEND: 10}
# Restated from ingestion.application.worker (config imports nothing from application); a test keeps them equal.
HOLD_MARGIN_SECONDS = 10.0
# The first extension is asked on the plain read lease, after reserve, deliver and release. Half a second
# covers those calls and the extension request: 0.25 s was measured to work and 0.1 s to fail.
FIRST_CALL_MARGIN_SECONDS = 0.5
# Longest lease one extension may ask of the local transport.
MAX_EXTENSION_SECONDS = 3600


class ConfigurationError(Exception):
    """Raised when ingestion configuration is invalid."""


def load_config(path: str | Path, env: Mapping[str, str]) -> dict[str, Any]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigurationError(f"config file unreadable {type(exc).__name__}") from exc
    return validate_config(raw, env)


def parse_port(raw: str) -> int:
    """Parse a listening port given as text: ASCII digits, 0..65535."""
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 5 and int(raw) <= MAX_PORT):
        raise ConfigurationError("port must be an integer 0..65535")
    return int(raw)


def validate_config(raw: Any, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = env or {}
    root = _expect_object(
        raw, "config", {"subscription", "transport", "polling", "resilience", "inputs", "destination", "output", "idempotency"}
    )
    transport = _transport_section(root.get("transport", {}), env)
    max_batch = MAX_BATCH_BY_BACKEND[transport["backend"]]
    inputs = _input_sections(root.get("inputs"), max_batch)
    visibilities = [inp.get("visibility_timeout_seconds", transport["visibility_timeout_seconds"]) for inp in inputs]
    output = _output_section(root.get("output"))
    _reject_repeated_topics(inputs, output["topic"])
    if transport["backend"] == AWS_BACKEND:
        _require_aws_mappings(transport, [inp["topic"] for inp in inputs], output["topic"])
    resilience = _resilience_section(root.get("resilience", {}))
    destination = _destination_section(root.get("destination"), min(visibilities))
    idempotency = _idempotency_section(root.get("idempotency"), max(visibilities))
    _require_room_to_hold(visibilities, resilience["max_pause_seconds"], destination, idempotency)
    return {
        "subscription": _require_match(root.get("subscription"), TOPIC_RE, "subscription"),
        "transport": transport,
        "polling": _polling_section(root.get("polling", {}), max_batch),
        "resilience": resilience,
        "inputs": inputs,
        "destination": destination,
        "output": output,
        "idempotency": idempotency,
    }


def _require_room_to_hold(
    visibilities: list[float], max_pause: float, destination: dict[str, Any], idempotency: dict[str, Any] | None
) -> None:
    """Refuses what would make the hold of a slow destination fall back to returning the message."""
    calls = destination["timeout_seconds"]
    names = "destination.timeout_seconds"
    if idempotency is not None:
        calls += 2 * idempotency["timeout_seconds"]
        names += " plus twice idempotency.timeout_seconds"
    if min(visibilities) < calls + FIRST_CALL_MARGIN_SECONDS:
        raise ConfigurationError(
            f"every visibility_timeout_seconds must be at least {names} plus {FIRST_CALL_MARGIN_SECONDS} seconds"
        )
    if max_pause + max(max(visibilities), calls + HOLD_MARGIN_SECONDS) > MAX_EXTENSION_SECONDS:
        raise ConfigurationError(
            "resilience.max_pause_seconds plus the longer of the longest visibility_timeout_seconds and "
            f"{names} plus {HOLD_MARGIN_SECONDS:g} seconds cannot exceed {MAX_EXTENSION_SECONDS}"
        )


def _transport_section(raw: Any, env: Mapping[str, str]) -> dict[str, Any]:
    section = _expect_object(
        raw,
        "transport",
        {
            "backend", "url", "max_deliveries", "visibility_timeout_seconds", "aws_region",
            "aws_endpoint_url", "local_emulator", "queue_urls", "dlq_urls", "topic_arns",
        },
    )
    backend = env.get("INGESTION_TRANSPORT_BACKEND", section.get("backend", "http"))
    if not isinstance(backend, str) or backend not in MAX_BATCH_BY_BACKEND:
        raise ConfigurationError("transport.backend must be http or aws_sqs_sns")
    endpoint = env.get("AWS_ENDPOINT_URL", section.get("aws_endpoint_url"))
    return {
        "backend": backend,
        "url": _validate_url(env.get("TRANSPORT_URL") or section.get("url", DEFAULT_TRANSPORT_URL), "transport.url"),
        "max_deliveries": int(_expect_num(section.get("max_deliveries", 5), "transport.max_deliveries", 1, 100, True)),
        "visibility_timeout_seconds": _expect_num(
            section.get("visibility_timeout_seconds", 30), "transport.visibility_timeout_seconds", 0.1, 3600
        ),
        "aws_region": _require_match(
            env.get("AWS_REGION", section.get("aws_region", "us-east-1")), REGION_RE, "transport.aws_region"
        ),
        "aws_endpoint_url": None if endpoint is None else _validate_url(endpoint, "transport.aws_endpoint_url"),
        "local_emulator": _expect_bool(section.get("local_emulator", False), "transport.local_emulator"),
        "queue_urls": _expect_topic_map(section.get("queue_urls", {}), "transport.queue_urls"),
        "dlq_urls": _expect_topic_map(section.get("dlq_urls", {}), "transport.dlq_urls"),
        "topic_arns": _expect_topic_map(section.get("topic_arns", {}), "transport.topic_arns"),
    }


def _polling_section(raw: Any, max_batch: int) -> dict[str, Any]:
    section = _expect_object(raw, "polling", {"max_messages", "wait_seconds"})
    return {
        "max_messages": int(_expect_num(section.get("max_messages", 10), "polling.max_messages", 1, max_batch, True)),
        "wait_seconds": _expect_num(section.get("wait_seconds", 1), "polling.wait_seconds", 0, 20),
    }


def _resilience_section(raw: Any) -> dict[str, Any]:
    section = _expect_object(
        raw, "resilience", {"backoff_strategy", "initial_pause_seconds", "max_pause_seconds", "single_read_on_recovery"}
    )
    initial = _expect_num(section.get("initial_pause_seconds", 2), "resilience.initial_pause_seconds", 0.01, 3600)
    maximum = _expect_num(section.get("max_pause_seconds", 60), "resilience.max_pause_seconds", 0.01, 3600)
    if initial > maximum:
        raise ConfigurationError("resilience.initial_pause_seconds cannot exceed max_pause_seconds")
    return {
        "backoff_strategy": _expect_choice(
            section.get("backoff_strategy", "exponential"),
            ("exponential", "exponential_jitter", "linear"),
            "resilience.backoff_strategy",
        ),
        "initial_pause_seconds": initial,
        "max_pause_seconds": maximum,
        "single_read_on_recovery": _expect_bool(
            section.get("single_read_on_recovery", True), "resilience.single_read_on_recovery"
        ),
    }


def _input_sections(raw: Any, max_batch: int) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise ConfigurationError("inputs must be a non-empty list")
    return [_input_section(item, f"inputs[{i}]", max_batch) for i, item in enumerate(raw)]


def _input_section(raw: Any, field: str, max_batch: int) -> dict[str, Any]:
    item = _expect_object(
        raw,
        field,
        {"topic", "event_type", "subject", "mapping", "when", "max_deliveries", "visibility_timeout_seconds", "batch_size"},
    )
    bad_mapping = validate_mapping_schema(item.get("mapping"), f"{field}.mapping")
    if bad_mapping:
        raise ConfigurationError(f"invalid mapping at {bad_mapping}")
    bad_when = validate_specification(item.get("when"), f"{field}.when")
    if bad_when:
        raise ConfigurationError(f"invalid when specification at {bad_when}")
    entry: dict[str, Any] = {
        "topic": _require_match(item.get("topic"), TOPIC_RE, f"{field}.topic"),
        "event_type": _require_match(item.get("event_type"), EVENT_TYPE_RE, f"{field}.event_type"),
        "subject": _optional_path(item.get("subject"), f"{field}.subject"),
        "mapping": item["mapping"],
        "when": item.get("when"),
    }
    if "max_deliveries" in item:
        entry["max_deliveries"] = int(_expect_num(item["max_deliveries"], f"{field}.max_deliveries", 1, 100, True))
    if "visibility_timeout_seconds" in item:
        entry["visibility_timeout_seconds"] = _expect_num(
            item["visibility_timeout_seconds"], f"{field}.visibility_timeout_seconds", 0.1, 3600
        )
    if "batch_size" in item:
        entry["batch_size"] = int(_expect_num(item["batch_size"], f"{field}.batch_size", 1, max_batch, True))
    return entry


def _destination_section(raw: Any, shortest_visibility: float) -> dict[str, Any]:
    section = _expect_object(raw, "destination", {"url", "health_url", "timeout_seconds", "headers"})
    url = _validate_url(section.get("url"), "destination.url", strip_slash=False)
    health_url = section.get("health_url")
    if health_url is None:
        parts = urlsplit(url)
        health_url = f"{parts.scheme}://{parts.netloc}/health"
    else:
        health_url = _validate_url(health_url, "destination.health_url", strip_slash=False)
    timeout = _expect_num(section.get("timeout_seconds", 5), "destination.timeout_seconds", 0.01, 3600)
    if timeout >= shortest_visibility:
        raise ConfigurationError("destination.timeout_seconds must be less than every visibility_timeout_seconds")
    return {
        "url": url,
        "health_url": health_url,
        "timeout_seconds": timeout,
        "headers": _expect_headers(section.get("headers", {}), "destination.headers"),
    }


def _output_section(raw: Any) -> dict[str, Any]:
    section = _expect_object(raw, "output", {"topic", "event_type", "on_no_subscriber"})
    return {
        "topic": _require_match(section.get("topic"), TOPIC_RE, "output.topic"),
        "event_type": _require_match(section.get("event_type"), EVENT_TYPE_RE, "output.event_type"),
        "on_no_subscriber": _expect_choice(
            section.get("on_no_subscriber", "reject"), ("reject", "continue"), "output.on_no_subscriber"
        ),
    }


def _idempotency_section(raw: Any, longest_visibility: float) -> dict[str, Any] | None:
    if raw is None:
        return None
    section = _expect_object(
        raw, "idempotency", {"url", "lease_seconds", "retention_seconds", "timeout_seconds", "on_unavailable", "key_path"}
    )
    lease = _expect_num(section.get("lease_seconds", 60), "idempotency.lease_seconds", 0.1, 3600)
    if lease < longest_visibility:
        raise ConfigurationError("idempotency.lease_seconds cannot be less than any visibility_timeout_seconds")
    return {
        "url": _validate_url(section.get("url"), "idempotency.url"),
        "lease_seconds": lease,
        "retention_seconds": _expect_num(
            section.get("retention_seconds", 86400), "idempotency.retention_seconds", 1, 2592000
        ),
        "timeout_seconds": _expect_num(section.get("timeout_seconds", 2), "idempotency.timeout_seconds", 0.01, 3600),
        "on_unavailable": _expect_choice(
            section.get("on_unavailable", "fail_closed"), ("fail_closed", "fail_open"), "idempotency.on_unavailable"
        ),
        "key_path": _optional_path(section.get("key_path"), "idempotency.key_path"),
    }


def _reject_repeated_topics(inputs: list[dict[str, Any]], output_topic: str) -> None:
    seen = {output_topic}
    for i, inp in enumerate(inputs):
        if inp["topic"] in seen:
            raise ConfigurationError(f"inputs[{i}].topic duplicates another input or output topic")
        seen.add(inp["topic"])


def _expect_object(val: Any, field: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(val, dict):
        raise ConfigurationError(f"{field} must be an object")
    unknown = sorted(str(key) for key in set(val) - allowed)
    if unknown:
        raise ConfigurationError(f"{field} has unknown keys {', '.join(unknown)}")
    return val


def _expect_choice(val: Any, choices: tuple[str, ...], field: str) -> str:
    if not isinstance(val, str) or val not in choices:
        raise ConfigurationError(f"{field} must be one of {', '.join(choices)}")
    return val


def _optional_path(val: Any, field: str) -> str | None:
    if val is not None and not is_valid_path(val):
        raise ConfigurationError(f"{field} must be valid path")
    return val


def _expect_headers(val: Any, field: str) -> dict[str, str]:
    if not isinstance(val, dict):
        raise ConfigurationError(f"{field} must be a map of strings")
    for name, value in val.items():
        if not _is_header(name, HEADER_NAME_RE) or not _is_header(value, HEADER_VALUE_RE):
            raise ConfigurationError(f"{field} has an invalid name or value")
    return dict(val)


def _is_header(val: Any, pattern: re.Pattern[str]) -> bool:
    return isinstance(val, str) and pattern.fullmatch(val) is not None


def _expect_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise ConfigurationError(f"{field} must be a boolean")
    return val


def _expect_topic_map(val: Any, field: str) -> dict[str, str]:
    if not isinstance(val, dict) or not all(isinstance(v, str) and v for v in val.values()):
        raise ConfigurationError(f"{field} must be a map of non-empty strings")
    if not all(isinstance(key, str) and TOPIC_RE.fullmatch(key) for key in val):
        raise ConfigurationError(f"{field} keys must be topic names")
    return dict(val)


def _require_aws_mappings(transport: dict[str, Any], input_topics: list[str], output_topic: str) -> None:
    for name in ("queue_urls", "dlq_urls"):
        missing = sorted(set(input_topics) - set(transport[name]))
        if missing:
            raise ConfigurationError(f"transport.{name} lacks input topics {', '.join(missing)}")
    if output_topic not in transport["topic_arns"]:
        raise ConfigurationError(f"transport.topic_arns lacks output topic {output_topic}")


def _require_match(val: Any, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(val, str) or not pattern.fullmatch(val):
        raise ConfigurationError(f"{field} has invalid format")
    return val


def _expect_num(val: Any, field: str, minimum: float, maximum: float, integer: bool = False) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ConfigurationError(f"{field} must be numeric")
    if not minimum <= val <= maximum:  # also rejects NaN, infinities and huge integers
        raise ConfigurationError(f"{field} out of range")
    if integer and float(val) != int(val):
        raise ConfigurationError(f"{field} must be an integer")
    return float(val)


def _validate_url(val: Any, field: str, strip_slash: bool = True) -> str:
    if not isinstance(val, str) or not URL_RE.fullmatch(val) or not _has_host_and_valid_port(val):
        raise ConfigurationError(f"{field} must be valid http or https URL")
    return val.rstrip("/") if strip_slash else val


def _has_host_and_valid_port(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return bool(parts.hostname) and (parts.port is None or parts.port <= MAX_PORT)
    except ValueError:
        return False
