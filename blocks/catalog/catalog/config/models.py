"""Typed configuration models for catalog."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SearchConfig:
    strategy: str = "weighted_fields"
    min_term_length: int = 3
    indexed_fields: tuple[str, ...] = ("name", "title", "purpose", "keywords", "when_to_use")
    field_weights: dict[str, float] = field(
        default_factory=lambda: {
            "name": 4.0,
            "keywords": 3.0,
            "title": 2.5,
            "purpose": 1.5,
            "when_to_use": 1.0,
        }
    )
    extra_stopwords: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReloadConfig:
    mode: str = "startup"
    ttl_seconds: float = 60.0


@dataclass(frozen=True)
class McpConfig:
    cache_ttl_ms: int = 300_000
    cache_scope: str = "public"
    default_locale: str = "en"


@dataclass(frozen=True)
class HttpConfig:
    host: str = "127.0.0.1"
    port: int = 8100


@dataclass(frozen=True)
class CatalogConfig:
    roots: tuple[str, ...] = ()
    search: SearchConfig = field(default_factory=SearchConfig)
    reload: ReloadConfig = field(default_factory=ReloadConfig)
    mcp: McpConfig = field(default_factory=McpConfig)
    http: HttpConfig = field(default_factory=HttpConfig)
