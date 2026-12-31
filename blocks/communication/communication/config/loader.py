"""Schema-aligned configuration and dynamic channel template loader for communication."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from communication.domain.templating import (
    PLACEHOLDER_RE,
    MessageTemplate,
    is_valid_path,
    validate_expression,
    validate_specification,
)

TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
CHANNEL_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
TEMPLATE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
EVENT_TYPE_RE = re.compile(r"^[a-z0-9]+(\.[a-z0-9-]+)+\.v[0-9]+$")
DEFAULT_TRANSPORT_URL = "http://127.0.0.1:8090"
BACKENDS = ("http", "aws_sqs_sns")
AWS_REGION_RE = re.compile(r"^[a-z]{2}(-[a-z]+)+-[0-9]{1,2}$")
MAX_LOCATOR_CHARS = 2048
SUBJECT_PREFIX = "Subject:"


class ConfigurationError(Exception):
    """Raised when communication configuration or templates are invalid."""


def load_config_and_templates(path: str | Path, env: Mapping[str, str]) -> tuple[dict[str, Any], dict[str, MessageTemplate]]:
    cfg_file = Path(path)
    try:
        raw = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"config file unreadable {type(exc).__name__}") from exc
    config = validate_config(raw, env, base_dir=cfg_file.parent)
    templates = load_templates(config)
    return config, templates


ROOT_KEYS = frozenset(
    {
        "subscription",
        "transport",
        "polling",
        "resilience",
        "source",
        "output",
        "templates_dir",
        "allow_external_templates_dir",
        "channels",
        "rules",
        "match_strategy",
        "on_missing_variable",
    }
)
POLLING_KEYS = frozenset({"max_messages", "wait_seconds"})
RESILIENCE_KEYS = frozenset({"backoff_strategy", "initial_pause_seconds", "max_pause_seconds", "single_read_on_recovery"})
SOURCE_KEYS = frozenset({"topic"})
OUTPUT_KEYS = frozenset({"topic", "event_type", "on_no_subscriber"})
CHANNEL_KEYS = frozenset({"recipient_path", "format", "max_length", "metadata"})
RULE_KEYS = frozenset({"when", "template", "channels"})
MAX_CHANNEL_LENGTH = 100_000


def validate_config(raw: Any, env: Mapping[str, str] | None = None, base_dir: Path | None = None) -> dict[str, Any]:
    env = env or {}
    root = _expect_dict(raw, "config")
    _reject_unknown(root, ROOT_KEYS, "config")
    transport = _validate_transport(root.get("transport", {}), env)
    source = _validate_source(root.get("source"))
    output = _validate_output(root.get("output"), source["topic"])
    _require_aws_wiring(transport, source["topic"], output["topic"])
    channels = _validate_channels(root.get("channels"))
    return {
        "subscription": _require_match(root.get("subscription"), TOPIC_RE, "subscription"),
        "transport": transport,
        "polling": _validate_polling(root.get("polling", {})),
        "resilience": _validate_resilience(root.get("resilience", {})),
        "source": source,
        "output": output,
        "templates_dir": _resolve_templates_dir(root, base_dir or Path.cwd()),
        "channels": channels,
        "rules": _validate_rules(root.get("rules"), channels),
        "match_strategy": _expect_choice(
            root.get("match_strategy", "first_match"), ("first_match", "all_matches"), "match_strategy"
        ),
        "on_missing_variable": _expect_choice(
            root.get("on_missing_variable", "dead_letter"), ("dead_letter", "skip_channel"), "on_missing_variable"
        ),
    }


def _validate_polling(raw: Any) -> dict[str, Any]:
    poll_raw = _expect_dict(raw, "polling")
    _reject_unknown(poll_raw, POLLING_KEYS, "polling")
    return {
        "max_messages": int(_expect_num(poll_raw.get("max_messages", 10), "polling.max_messages", 1, 100, True)),
        "wait_seconds": _expect_num(poll_raw.get("wait_seconds", 5), "polling.wait_seconds", 0, 20),
    }


def _validate_resilience(raw: Any) -> dict[str, Any]:
    res_raw = _expect_dict(raw, "resilience")
    _reject_unknown(res_raw, RESILIENCE_KEYS, "resilience")
    init_pause = _expect_num(res_raw.get("initial_pause_seconds", 2), "resilience.initial_pause_seconds", 0.01, 3600)
    max_pause = _expect_num(res_raw.get("max_pause_seconds", 60), "resilience.max_pause_seconds", 0.01, 3600)
    if init_pause > max_pause:
        raise ConfigurationError("resilience.initial_pause_seconds cannot exceed max_pause_seconds")
    return {
        "backoff_strategy": _expect_choice(
            res_raw.get("backoff_strategy", "exponential"),
            ("exponential", "exponential_jitter", "linear"),
            "resilience.backoff_strategy",
        ),
        "initial_pause_seconds": init_pause,
        "max_pause_seconds": max_pause,
        "single_read_on_recovery": _expect_bool(
            res_raw.get("single_read_on_recovery", True), "resilience.single_read_on_recovery"
        ),
    }


def _validate_source(raw: Any) -> dict[str, Any]:
    src_raw = _expect_dict(raw, "source")
    _reject_unknown(src_raw, SOURCE_KEYS, "source")
    return {"topic": _require_match(src_raw.get("topic"), TOPIC_RE, "source.topic")}


def _validate_output(raw: Any, source_topic: str) -> dict[str, Any]:
    out_raw = _expect_dict(raw, "output")
    _reject_unknown(out_raw, OUTPUT_KEYS, "output")
    topic = _require_match(out_raw.get("topic"), TOPIC_RE, "output.topic")
    if topic == source_topic:
        raise ConfigurationError("output.topic cannot equal source.topic")
    return {
        "topic": topic,
        "event_type": _require_match(out_raw.get("event_type"), EVENT_TYPE_RE, "output.event_type"),
        "on_no_subscriber": _expect_choice(
            out_raw.get("on_no_subscriber", "reject"), ("reject", "continue"), "output.on_no_subscriber"
        ),
    }


def _resolve_templates_dir(root: dict[str, Any], base_dir: Path) -> str:
    """Resolve templates_dir; it must stay inside the config folder unless the operator opts out."""
    raw = root.get("templates_dir")
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ConfigurationError("templates_dir is required")
    allow_external = _expect_bool(root.get("allow_external_templates_dir", False), "allow_external_templates_dir")
    try:
        base = base_dir.resolve()
        resolved = (base / raw).resolve()
    except (OSError, ValueError) as exc:
        raise ConfigurationError("templates_dir is not a usable path") from exc
    if not allow_external and not resolved.is_relative_to(base):
        raise ConfigurationError("templates_dir must stay inside the config folder (see allow_external_templates_dir)")
    return str(resolved)


def _validate_channels(raw: Any) -> dict[str, dict[str, Any]]:
    channels_raw = _expect_dict(raw, "channels")
    if not channels_raw:
        raise ConfigurationError("channels must declare at least one channel")
    return {name: _validate_channel(name, value) for name, value in channels_raw.items()}


def _validate_channel(name: Any, raw: Any) -> dict[str, Any]:
    field = f"channels.{name}"
    _require_match(name, CHANNEL_RE, field)
    ch_obj = _expect_dict(raw, field)
    _reject_unknown(ch_obj, CHANNEL_KEYS, field)
    recipient_path = ch_obj.get("recipient_path")
    if not is_valid_path(recipient_path):
        raise ConfigurationError(f"{field}.recipient_path invalid")
    max_length = ch_obj.get("max_length")
    if max_length is not None:
        max_length = int(_expect_num(max_length, f"{field}.max_length", 1, MAX_CHANNEL_LENGTH, True))
    return {
        "recipient_path": recipient_path,
        "format": _expect_choice(ch_obj.get("format", "plain"), ("plain", "subject_and_body"), f"{field}.format"),
        "max_length": max_length,
        "metadata": dict(_expect_dict(ch_obj.get("metadata", {}), f"{field}.metadata")),
    }


def _validate_rules(raw: Any, channels: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise ConfigurationError("rules must be a non-empty list")
    return [_validate_rule(item, f"rules[{index}]", channels) for index, item in enumerate(raw)]


def _validate_rule(raw: Any, field: str, channels: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rule = _expect_dict(raw, field)
    _reject_unknown(rule, RULE_KEYS, field)
    template = _require_match(rule.get("template"), TEMPLATE_RE, f"{field}.template")
    bad_when = validate_specification(rule.get("when"), f"{field}.when")
    if bad_when:
        raise ConfigurationError(f"invalid rule specification at {bad_when}")
    rule_channels = rule.get("channels")
    if not isinstance(rule_channels, list) or not rule_channels:
        raise ConfigurationError(f"{field}.channels must be non-empty list")
    for channel in rule_channels:
        if not isinstance(channel, str) or channel not in channels:
            raise ConfigurationError(f"{field}.channels references an undeclared channel")
    return {"when": rule.get("when"), "template": template, "channels": list(dict.fromkeys(rule_channels))}


def load_templates(config: dict[str, Any]) -> dict[str, MessageTemplate]:
    templates: dict[str, MessageTemplate] = {}
    base = Path(config["templates_dir"])
    channels_cfg = config["channels"]
    for rule in config["rules"]:
        tpl_name = rule["template"]
        if tpl_name not in templates:
            templates[tpl_name] = _load_single_template(base / tpl_name, tpl_name, channels_cfg)
        for ch in rule["channels"]:
            if ch not in templates[tpl_name].channel_parts:
                raise ConfigurationError(f"template {tpl_name} does not declare channel {ch}")
    return templates


def _load_single_template(folder: Path, name: str, channels_cfg: dict[str, dict[str, Any]]) -> MessageTemplate:
    meta_path = folder / "template.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"{name}/template.json unreadable") from exc
    if not isinstance(meta, dict):
        raise ConfigurationError(f"{name}/template.json must be object")
    version = meta.get("version")
    if not isinstance(version, str) or not SEMVER_RE.fullmatch(version):
        raise ConfigurationError(f"{name}/template.json invalid semver version")
    declared_channels = meta.get("channels")
    if not isinstance(declared_channels, list) or not declared_channels:
        raise ConfigurationError(f"{name}/template.json channels must be non-empty list")

    channel_parts: dict[str, dict[str, str]] = {}
    for ch in declared_channels:
        if ch not in channels_cfg:
            raise ConfigurationError(f"{name}/template.json references undeclared channel {ch}")
        channel_parts[ch] = _read_channel_file(folder / f"{ch}.txt", channels_cfg[ch]["format"])
    return MessageTemplate(name=name, version=version, channel_parts=channel_parts)


def _read_channel_file(file_path: Path, fmt: str) -> dict[str, str]:
    label = f"{file_path.parent.name}/{file_path.name}"
    try:
        text = file_path.read_text(encoding="utf-8-sig").rstrip("\n")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigurationError(f"{label} missing or not UTF-8") from exc
    for match in PLACEHOLDER_RE.finditer(text):
        if not validate_expression(match.group(1)):
            raise ConfigurationError(f"{label} invalid placeholder expression {match.group(0)}")
    if fmt == "plain":
        return {"body": text}
    first, _, rest = text.partition("\n")
    second, _, body = rest.partition("\n")
    if not first.startswith(SUBJECT_PREFIX) or second.strip():
        raise ConfigurationError(f"{label} must start with '{SUBJECT_PREFIX}' followed by blank line")
    return {"subject": first.removeprefix(SUBJECT_PREFIX).strip(), "body": body}


TRANSPORT_KEYS = frozenset(
    {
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
)


def _validate_transport(raw: Any, env: Mapping[str, str]) -> dict[str, Any]:
    tr_raw = _expect_dict(raw, "transport")
    _reject_unknown(tr_raw, TRANSPORT_KEYS, "transport")
    backend = env.get("COMMUNICATION_TRANSPORT_BACKEND", tr_raw.get("backend", "http"))
    if not isinstance(backend, str) or backend not in BACKENDS:
        raise ConfigurationError("transport.backend must be http or aws_sqs_sns")
    endpoint = env.get("AWS_ENDPOINT_URL", tr_raw.get("aws_endpoint_url"))
    return {
        "backend": backend,
        "url": _validate_url(env.get("TRANSPORT_URL") or tr_raw.get("url", DEFAULT_TRANSPORT_URL), "transport.url"),
        "max_deliveries": int(_expect_num(tr_raw.get("max_deliveries", 5), "transport.max_deliveries", 1, 100, True)),
        "visibility_timeout_seconds": _expect_num(
            tr_raw.get("visibility_timeout_seconds", 30), "transport.visibility_timeout_seconds", 0.1, 3600
        ),
        "aws_region": _require_match(
            env.get("AWS_REGION", tr_raw.get("aws_region", "us-east-1")), AWS_REGION_RE, "transport.aws_region"
        ),
        "aws_endpoint_url": None if endpoint is None else _validate_url(endpoint, "transport.aws_endpoint_url"),
        "local_emulator": _expect_bool(tr_raw.get("local_emulator", False), "transport.local_emulator"),
        "queue_urls": _expect_topic_map(tr_raw.get("queue_urls", {}), "transport.queue_urls"),
        "dlq_urls": _expect_topic_map(tr_raw.get("dlq_urls", {}), "transport.dlq_urls"),
        "topic_arns": _expect_topic_map(tr_raw.get("topic_arns", {}), "transport.topic_arns"),
    }


def _require_aws_wiring(transport: dict[str, Any], source_topic: str, output_topic: str) -> None:
    """On AWS the consumed topic needs its queue and DLQ, and the output topic needs its SNS ARN."""
    if transport["backend"] != "aws_sqs_sns":
        return
    for key, topic in (("queue_urls", source_topic), ("dlq_urls", source_topic), ("topic_arns", output_topic)):
        if topic not in transport[key]:
            raise ConfigurationError(f"transport.{key} must declare {topic} for backend aws_sqs_sns")


def _reject_unknown(val: dict[str, Any], allowed: frozenset[str], field: str) -> None:
    unknown = sorted(str(key) for key in set(val) - allowed)
    if unknown:
        raise ConfigurationError(f"unknown {field} keys {', '.join(unknown)}")


def _expect_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise ConfigurationError(f"{field} must be true or false")
    return val


def _expect_topic_map(val: Any, field: str) -> dict[str, str]:
    """Map of topic name to a non-empty resource locator (queue URL or topic ARN)."""
    entries = _expect_dict(val, field)
    for topic, locator in entries.items():
        _require_match(topic, TOPIC_RE, f"{field} key")
        if not isinstance(locator, str) or not locator.strip() or len(locator) > MAX_LOCATOR_CHARS:
            raise ConfigurationError(f"{field}.{topic} must be a non-empty string")
    return dict(entries)


def _expect_dict(val: Any, field: str) -> dict[str, Any]:
    if not isinstance(val, dict):
        raise ConfigurationError(f"{field} must be an object")
    return val


def _require_match(val: Any, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(val, str) or not pattern.fullmatch(val):
        raise ConfigurationError(f"{field} has invalid format")
    return val


def _expect_choice(val: Any, choices: tuple[str, ...], field: str) -> str:
    if not isinstance(val, str) or val not in choices:
        raise ConfigurationError(f"{field} must be one of {', '.join(choices)}")
    return val


def _expect_num(val: Any, field: str, minimum: float, maximum: float, integer: bool = False) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ConfigurationError(f"{field} must be numeric")
    if not minimum <= val <= maximum:
        raise ConfigurationError(f"{field} out of range")
    if integer and float(val) != int(val):
        raise ConfigurationError(f"{field} must be an integer")
    return float(val)


def _validate_url(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.isascii():
        raise ConfigurationError(f"{field} must be valid http or https URL")
    try:
        parts = urlsplit(val)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname) and (parts.port or 1) > 0
    except ValueError:
        valid = False
    if not valid or any(char.isspace() for char in val):
        raise ConfigurationError(f"{field} must be valid http or https URL")
    return val.rstrip("/")
