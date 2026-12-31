"""Loads and validates the block configuration. Agrees with contracts/config.schema.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

DEFAULTS = {"host": "127.0.0.1", "port": 8300}
ENV_PREFIX = "__ENV__"
MAX_PORT = 65535


class ConfigurationError(Exception):
    """The configuration is invalid; the message names the offending field."""


def load_config(path: str | Path | None, env: Mapping[str, str]) -> dict[str, Any]:
    raw = _read_file(path) if path else {}
    return validate_config(_apply_env(raw, env))


def validate_config(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigurationError("configuration must be a JSON object")
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        raise ConfigurationError(f"unknown field {unknown[0]}")
    config = DEFAULTS | raw
    if not isinstance(config["host"], str) or not config["host"]:
        raise ConfigurationError("host must be a non-empty string")
    port = config["port"]
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= MAX_PORT:
        raise ConfigurationError(f"port must be an integer 0..{MAX_PORT}")
    return config


def _read_file(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"cannot read configuration {path}: {exc}") from exc


def _apply_env(raw: Any, env: Mapping[str, str]) -> Any:
    if not isinstance(raw, dict):
        return raw
    merged = dict(raw)
    if f"{ENV_PREFIX}_HOST" in env:
        merged["host"] = env[f"{ENV_PREFIX}_HOST"]
    if f"{ENV_PREFIX}_PORT" in env:
        merged["port"] = _port_from_env(env[f"{ENV_PREFIX}_PORT"])
    return merged


def _port_from_env(value: str) -> int:
    if not (value.isascii() and value.isdigit()) or len(value) > 5:
        raise ConfigurationError(f"{ENV_PREFIX}_PORT must be an integer 0..{MAX_PORT}")
    return int(value)
