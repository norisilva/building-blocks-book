"""Schema-aligned configuration loader for distributor block."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from distributor.domain.projection import validate_mapping_schema, validate_specification

TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
TARGET_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
EVENT_TYPE_RE = re.compile(r"^[a-z0-9]+(\.[a-z0-9-]+)+\.v[0-9]+$")
REGION_RE = re.compile(r"^[a-z0-9-]{1,32}$")
URL_RE = re.compile(r"^https?://[A-Za-z0-9\[][!-~]*$")
TOPIC_TEMPLATE_RE = re.compile(r"^([a-z0-9.-]|\{\{ *[$@](\.[A-Za-z0-9_-]+)+ *\}\})+$")
MAX_TOPIC_TEMPLATE_LENGTH = 256
DEFAULT_TRANSPORT_URL = "http://127.0.0.1:8090"
AWS_MAX_MESSAGES = 10
BACKENDS = ("http", "aws_sqs_sns")
BACKOFF_STRATEGIES = ("exponential", "exponential_jitter", "linear")
NO_SUBSCRIBER_POLICIES = ("reject", "continue")
MISSING_FIELD_POLICIES = ("dead_letter", "skip_target", "use_null")

ROOT_KEYS = {"subscription", "transport", "polling", "resilience", "source", "sources", "targets"}
TRANSPORT_KEYS = {
    "backend",
    "url",
    "max_deliveries",
    "visibility_timeout_seconds",
    "aws_region",
    "aws_endpoint_url",
    "local_emulator",
    "queue_urls",
    "dlq_urls",
    "topic_arns",
}
POLLING_KEYS = {"max_messages", "wait_seconds"}
RESILIENCE_KEYS = {"backoff_strategy", "initial_pause_seconds", "max_pause_seconds", "single_read_on_recovery"}
SOURCE_KEYS = {"topic"}
TARGET_KEYS = {
    "name",
    "topic",
    "topic_template",
    "allowed_topics",
    "event_type",
    "when",
    "mapping",
    "on_no_subscriber",
    "on_missing_field",
}


class ConfigurationError(Exception):
    """Raised when distributor configuration is invalid."""


def load_config(path: str | Path, env: Mapping[str, str]) -> dict[str, Any]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_constant=_reject_constant)
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigurationError(f"config file unreadable {type(exc).__name__}") from exc
    return validate_config(raw, env)


def _reject_constant(literal: str) -> None:
    """NaN and the infinities are not JSON; the schema rejects them, so the file is refused."""
    raise ValueError(f"non-finite number {literal}")


def validate_config(raw: Any, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = env or {}
    root = _expect_object(raw, "config", ROOT_KEYS)
    transport = _load_transport(root.get("transport", {}), env)
    polling = _load_polling(root.get("polling", {}))
    sources = _load_sources(root)
    source_topics = {source["topic"] for source in sources}
    targets = _load_targets(root.get("targets"), source_topics)
    if transport["backend"] == "aws_sqs_sns":
        _check_aws_backend(transport, polling, sources, targets)
    return {
        "subscription": _require_match(root.get("subscription"), TOPIC_RE, "subscription"),
        "transport": transport,
        "polling": polling,
        "resilience": _load_resilience(root.get("resilience", {})),
        "sources": sources,
        "targets": targets,
    }


def _load_transport(raw: Any, env: Mapping[str, str]) -> dict[str, Any]:
    section = _expect_object(raw, "transport", TRANSPORT_KEYS)
    endpoint = env.get("AWS_ENDPOINT_URL", section.get("aws_endpoint_url"))
    return {
        "backend": _expect_choice(
            env.get("DISTRIBUTOR_TRANSPORT_BACKEND", section.get("backend", "http")), BACKENDS, "transport.backend"
        ),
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
        "queue_urls": _expect_string_map(section.get("queue_urls", {}), "transport.queue_urls"),
        "dlq_urls": _expect_string_map(section.get("dlq_urls", {}), "transport.dlq_urls"),
        "topic_arns": _expect_string_map(section.get("topic_arns", {}), "transport.topic_arns"),
    }


def _load_polling(raw: Any) -> dict[str, Any]:
    section = _expect_object(raw, "polling", POLLING_KEYS)
    return {
        "max_messages": int(_expect_num(section.get("max_messages", 10), "polling.max_messages", 1, 100, True)),
        "wait_seconds": _expect_num(section.get("wait_seconds", 5), "polling.wait_seconds", 0, 20),
    }


def _load_resilience(raw: Any) -> dict[str, Any]:
    section = _expect_object(raw, "resilience", RESILIENCE_KEYS)
    initial = _expect_num(section.get("initial_pause_seconds", 2), "resilience.initial_pause_seconds", 0.01, 3600)
    maximum = _expect_num(section.get("max_pause_seconds", 60), "resilience.max_pause_seconds", 0.01, 3600)
    if initial > maximum:
        raise ConfigurationError("resilience.initial_pause_seconds cannot exceed max_pause_seconds")
    return {
        "backoff_strategy": _expect_choice(
            section.get("backoff_strategy", "exponential"), BACKOFF_STRATEGIES, "resilience.backoff_strategy"
        ),
        "initial_pause_seconds": initial,
        "max_pause_seconds": maximum,
        "single_read_on_recovery": _expect_bool(
            section.get("single_read_on_recovery", True), "resilience.single_read_on_recovery"
        ),
    }


def _load_sources(root: dict[str, Any]) -> list[dict[str, Any]]:
    if "sources" in root and "source" in root:
        raise ConfigurationError("specify either source or sources, not both")
    if "source" in root:
        return [_load_source(root["source"], "source")]
    if "sources" not in root:
        raise ConfigurationError("source or sources is required")
    items = _expect_list(root["sources"], "sources")
    sources = [_load_source(item, f"sources[{index}]") for index, item in enumerate(items)]
    if len({source["topic"] for source in sources}) != len(sources):
        raise ConfigurationError("duplicate source topics")
    return sources


def _load_source(raw: Any, field: str) -> dict[str, Any]:
    source = _expect_object(raw, field, SOURCE_KEYS)
    return {"topic": _require_match(source.get("topic"), TOPIC_RE, f"{field}.topic")}


def _load_targets(raw: Any, source_topics: set[str]) -> list[dict[str, Any]]:
    targets = [
        _load_target(item, f"targets[{index}]", source_topics)
        for index, item in enumerate(_expect_list(raw, "targets"))
    ]
    names = [target["name"] for target in targets]
    for name in names:
        if names.count(name) > 1:
            raise ConfigurationError(f"duplicate target name {name}")
    return targets


def _load_target(raw: Any, field: str, source_topics: set[str]) -> dict[str, Any]:
    target = _expect_object(raw, field, TARGET_KEYS)
    name = _require_match(target.get("name"), TARGET_NAME_RE, f"{field}.name")
    event_type = _require_match(target.get("event_type"), EVENT_TYPE_RE, f"{field}.event_type")
    bad_when = validate_specification(target.get("when"), f"{field}.when")
    if bad_when:
        raise ConfigurationError(f"invalid specification at {bad_when}")
    bad_mapping = validate_mapping_schema(target.get("mapping"), f"{field}.mapping")
    if bad_mapping:
        raise ConfigurationError(f"invalid mapping at {bad_mapping}")
    return {
        "name": name,
        **_load_destination(target, field, source_topics),
        "event_type": event_type,
        "when": target.get("when"),
        "mapping": target["mapping"],
        "on_no_subscriber": _expect_choice(
            target.get("on_no_subscriber", "reject"), NO_SUBSCRIBER_POLICIES, f"{field}.on_no_subscriber"
        ),
        "on_missing_field": _expect_choice(
            target.get("on_missing_field", "dead_letter"), MISSING_FIELD_POLICIES, f"{field}.on_missing_field"
        ),
    }


def _load_destination(target: dict[str, Any], field: str, source_topics: set[str]) -> dict[str, Any]:
    """A target publishes either to one fixed topic or to a template restricted by allowed_topics."""
    if ("topic" in target) == ("topic_template" in target):
        raise ConfigurationError(f"{field} requires exactly one of topic or topic_template")
    if "topic" in target:
        if "allowed_topics" in target:
            raise ConfigurationError(f"{field}.allowed_topics only applies with topic_template")
        topics = [_require_match(target["topic"], TOPIC_RE, f"{field}.topic")]
        destination = {"topic": topics[0], "topic_template": None, "allowed_topics": []}
    else:
        template = target["topic_template"]
        if not isinstance(template, str) or len(template) > MAX_TOPIC_TEMPLATE_LENGTH:
            raise ConfigurationError(f"{field}.topic_template has invalid format")
        _require_match(template, TOPIC_TEMPLATE_RE, f"{field}.topic_template")
        items = _expect_list(target.get("allowed_topics"), f"{field}.allowed_topics")
        topics = [
            _require_match(item, TOPIC_RE, f"{field}.allowed_topics[{index}]") for index, item in enumerate(items)
        ]
        destination = {"topic": None, "topic_template": template, "allowed_topics": topics}
    if source_topics.intersection(topics):
        raise ConfigurationError(f"{field} cannot publish to a source topic")
    return destination


def _check_aws_backend(
    transport: dict[str, Any], polling: dict[str, Any], sources: list[dict[str, Any]], targets: list[dict[str, Any]]
) -> None:
    """The AWS backend needs a queue and a DLQ per source, an ARN per publishable topic and SQS-sized batches."""
    if polling["max_messages"] > AWS_MAX_MESSAGES:
        raise ConfigurationError(f"polling.max_messages cannot exceed {AWS_MAX_MESSAGES} with aws_sqs_sns")
    for source in sources:
        for field in ("queue_urls", "dlq_urls"):
            if source["topic"] not in transport[field]:
                raise ConfigurationError(f"transport.{field} is missing source topic {source['topic']}")
    for target in targets:
        for topic in [target["topic"]] if target["topic"] else target["allowed_topics"]:
            if topic not in transport["topic_arns"]:
                raise ConfigurationError(f"transport.topic_arns is missing target topic {topic}")


def _expect_object(val: Any, field: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(val, dict):
        raise ConfigurationError(f"{field} must be an object")
    unknown = sorted(set(val) - allowed)
    if unknown:
        raise ConfigurationError(f"{field} has unknown keys {', '.join(unknown)}")
    return val


def _expect_list(val: Any, field: str) -> list[Any]:
    if not isinstance(val, list) or not val:
        raise ConfigurationError(f"{field} must be a non-empty list")
    return val


def _expect_choice(val: Any, choices: tuple[str, ...], field: str) -> str:
    if not isinstance(val, str) or val not in choices:
        raise ConfigurationError(f"{field} must be one of {', '.join(choices)}")
    return val


def _expect_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise ConfigurationError(f"{field} must be a boolean")
    return val


def _expect_string_map(val: Any, field: str) -> dict[str, str]:
    if not isinstance(val, dict) or not all(isinstance(item, str) and item for item in val.values()):
        raise ConfigurationError(f"{field} must be an object of non-empty strings")
    return dict(val)


def _require_match(val: Any, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(val, str) or not pattern.fullmatch(val):
        raise ConfigurationError(f"{field} has invalid format")
    return val


def _expect_num(val: Any, field: str, minimum: float, maximum: float, integer: bool = False) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ConfigurationError(f"{field} must be numeric")
    if not minimum <= val <= maximum:
        raise ConfigurationError(f"{field} out of range")
    if integer and not float(val).is_integer():
        raise ConfigurationError(f"{field} must be an integer")
    return float(val)


def _validate_url(val: Any, field: str) -> str:
    if not isinstance(val, str) or not URL_RE.fullmatch(val):
        raise ConfigurationError(f"{field} must be valid http or https URL")
    try:
        hostname = urlsplit(val).hostname
    except ValueError as exc:
        raise ConfigurationError(f"{field} must be valid http or https URL") from exc
    if not hostname:
        raise ConfigurationError(f"{field} must be valid http or https URL")
    return val.rstrip("/")
