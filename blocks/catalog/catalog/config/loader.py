"""Configuration loader for catalog with strict validation and environment precedence.

Every rule enforced here is also declared in contracts/config.schema.json.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Mapping

from catalog.config.models import CatalogConfig, HttpConfig, McpConfig, ReloadConfig, SearchConfig

ALLOWED_ROOT_KEYS = frozenset({"roots", "search", "reload", "mcp", "http"})
ALLOWED_SEARCH_KEYS = frozenset({"strategy", "min_term_length", "indexed_fields", "field_weights", "extra_stopwords"})
ALLOWED_RELOAD_KEYS = frozenset({"mode", "ttl_seconds"})
ALLOWED_MCP_KEYS = frozenset({"cache_ttl_ms", "cache_scope", "default_locale"})
ALLOWED_HTTP_KEYS = frozenset({"host", "port"})

ALLOWED_STRATEGIES = ("term_frequency", "weighted_fields")
ALLOWED_RELOAD_MODES = ("on_demand", "startup", "ttl")
ALLOWED_CACHE_SCOPES = ("private", "public")
ALLOWED_LOCALES = ("en", "pt-BR")
SEARCHABLE_FIELDS = ("name", "title", "purpose", "keywords", "when_to_use", "when_not_to_use")

MAX_FIELD_WEIGHT = 1000
MAX_RELOAD_TTL_SECONDS = 86_400
MAX_CACHE_TTL_MS = 86_400_000
MAX_PORT = 65_535


class ConfigurationError(Exception):
    """Raised when catalog configuration is invalid."""


def default_blocks_root() -> Path:
    return Path(__file__).resolve().parents[3]


def load_config(config_path: str | Path | None, env: Mapping[str, str]) -> CatalogConfig:
    resolved = config_path or env.get("CATALOG_CONFIG")
    if not resolved:
        return validate_config({}, env)
    config_file = Path(resolved)
    return validate_config(_read_json_file(config_file), env, base_dir=config_file.parent)


def validate_config(
    raw: Any,
    env: Mapping[str, str] | None = None,
    base_dir: Path | None = None,
) -> CatalogConfig:
    env = env or {}
    root = _section(raw, "config root", ALLOWED_ROOT_KEYS)
    return CatalogConfig(
        roots=_roots(root, env, base_dir or Path.cwd()),
        search=_search(_section(root.get("search", {}), "search", ALLOWED_SEARCH_KEYS)),
        reload=_reload(_section(root.get("reload", {}), "reload", ALLOWED_RELOAD_KEYS)),
        mcp=_mcp(_section(root.get("mcp", {}), "mcp", ALLOWED_MCP_KEYS)),
        http=_http(_section(root.get("http", {}), "http", ALLOWED_HTTP_KEYS), env),
    )


def _read_json_file(config_file: Path) -> Any:
    try:
        return json.loads(config_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigurationError(f"config file unreadable {type(exc).__name__}") from exc


def _section(value: Any, field: str, allowed_keys: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{field} must be an object")
    unknown = sorted(str(key) for key in value if key not in allowed_keys)
    if unknown:
        raise ConfigurationError(f"{field} has unknown fields {', '.join(unknown)}")
    return value


def _roots(root: dict[str, Any], env: Mapping[str, str], base_dir: Path) -> tuple[str, ...]:
    override = [part.strip() for part in env.get("CATALOG_ROOTS", "").split(os.pathsep)]
    override = [part for part in override if part]
    if override:
        return tuple(_root_path(part, "CATALOG_ROOTS", base_dir) for part in override)
    if "roots" not in root:
        return (str(default_blocks_root()),)
    declared = root["roots"]
    if not isinstance(declared, list) or not declared:
        raise ConfigurationError("roots must be a non-empty list of paths")
    return tuple(_root_path(item, "roots", base_dir) for item in declared)


def _root_path(value: Any, field: str, base_dir: Path) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ConfigurationError(f"{field} must contain non-empty paths without NUL bytes")
    path = Path(value)
    return value if path.is_absolute() else str((base_dir / path).resolve())


def _search(section: dict[str, Any]) -> SearchConfig:
    defaults = SearchConfig()
    return SearchConfig(
        strategy=_choice(section.get("strategy", defaults.strategy), "search.strategy", ALLOWED_STRATEGIES),
        min_term_length=_integer(section.get("min_term_length", defaults.min_term_length), "search.min_term_length", 1, 10),
        indexed_fields=_indexed_fields(section.get("indexed_fields", list(defaults.indexed_fields))),
        field_weights=_field_weights(section.get("field_weights", defaults.field_weights)),
        extra_stopwords=_stopwords(section.get("extra_stopwords", [])),
    )


def _indexed_fields(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigurationError("search.indexed_fields must be a non-empty list")
    return tuple(_choice(item, "search.indexed_fields", SEARCHABLE_FIELDS) for item in value)


def _field_weights(value: Any) -> dict[str, float]:
    if not isinstance(value, dict) or not value:
        raise ConfigurationError("search.field_weights must be a non-empty object")
    return {
        _choice(name, "search.field_weights", SEARCHABLE_FIELDS): _number(
            weight, f"search.field_weights.{name}", 0, MAX_FIELD_WEIGHT
        )
        for name, weight in value.items()
    }


def _stopwords(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ConfigurationError("search.extra_stopwords must be a list")
    return tuple(_non_empty_string(item, "search.extra_stopwords") for item in value)


def _reload(section: dict[str, Any]) -> ReloadConfig:
    defaults = ReloadConfig()
    ttl_seconds = _number(section.get("ttl_seconds", defaults.ttl_seconds), "reload.ttl_seconds", 0, MAX_RELOAD_TTL_SECONDS)
    if ttl_seconds == 0:
        raise ConfigurationError("reload.ttl_seconds must be greater than zero")
    return ReloadConfig(
        mode=_choice(section.get("mode", defaults.mode), "reload.mode", ALLOWED_RELOAD_MODES),
        ttl_seconds=ttl_seconds,
    )


def _mcp(section: dict[str, Any]) -> McpConfig:
    defaults = McpConfig()
    return McpConfig(
        cache_ttl_ms=_integer(section.get("cache_ttl_ms", defaults.cache_ttl_ms), "mcp.cache_ttl_ms", 0, MAX_CACHE_TTL_MS),
        cache_scope=_choice(section.get("cache_scope", defaults.cache_scope), "mcp.cache_scope", ALLOWED_CACHE_SCOPES),
        default_locale=_choice(section.get("default_locale", defaults.default_locale), "mcp.default_locale", ALLOWED_LOCALES),
    )


def _http(section: dict[str, Any], env: Mapping[str, str]) -> HttpConfig:
    defaults = HttpConfig()
    if "CATALOG_HOST" in env:
        host = _non_empty_string(env["CATALOG_HOST"], "CATALOG_HOST")
    else:
        host = _non_empty_string(section.get("host", defaults.host), "http.host")
    if "CATALOG_PORT" in env:
        port = _port_from_text(env["CATALOG_PORT"])
    else:
        port = _integer(section.get("port", defaults.port), "http.port", 0, MAX_PORT)
    return HttpConfig(host=host, port=port)


def _port_from_text(text: str) -> int:
    if not (text.isascii() and text.isdigit()) or len(text) > len(str(MAX_PORT)) or int(text) > MAX_PORT:
        raise ConfigurationError(f"CATALOG_PORT must be integer 0..{MAX_PORT}")
    return int(text)


def _choice(value: Any, field: str, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ConfigurationError(f"{field} must be one of {', '.join(allowed)}")
    return value


def _non_empty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigurationError(f"{field} must be a non-empty string")
    return value


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not is_number or (isinstance(value, float) and not math.isfinite(value)) or not minimum <= value <= maximum:
        raise ConfigurationError(f"{field} must be a number {minimum}..{maximum}")
    return float(value)


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    number = _number(value, field, minimum, maximum)
    if not number.is_integer():
        raise ConfigurationError(f"{field} must be an integer {minimum}..{maximum}")
    return int(number)
