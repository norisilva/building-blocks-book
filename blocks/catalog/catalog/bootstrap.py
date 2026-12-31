"""Composition Root wiring catalog repository, search strategy, HTTP, and MCP adapters."""

from __future__ import annotations

from pathlib import Path

from catalog.adapters.inbound.http_server import CatalogHttpServer
from catalog.adapters.inbound.mcp_server import CatalogMcpServer
from catalog.adapters.outbound.filesystem_repository import FilesystemCatalogRepository
from catalog.adapters.outbound.observability import JsonStderrLogger
from catalog.application.service import CatalogService
from catalog.config.models import CatalogConfig
from catalog.domain.search import (
    DEFAULT_STOPWORDS,
    SearchStrategy,
    TermFrequencySearchStrategy,
    WeightedFieldsSearchStrategy,
)


def build_search_strategy(config: CatalogConfig) -> SearchStrategy:
    if config.search.strategy == "term_frequency":
        return TermFrequencySearchStrategy(config.search.indexed_fields)
    return WeightedFieldsSearchStrategy(config.search.field_weights)


def build_service(config: CatalogConfig) -> CatalogService:
    repository = FilesystemCatalogRepository(tuple(Path(r) for r in config.roots))
    strategy = build_search_strategy(config)
    stopwords = DEFAULT_STOPWORDS | frozenset(config.search.extra_stopwords)
    return CatalogService(
        repository=repository,
        search_strategy=strategy,
        min_term_length=config.search.min_term_length,
        stopwords=stopwords,
        reload_mode=config.reload.mode,
        reload_ttl_seconds=config.reload.ttl_seconds,
        default_locale=config.mcp.default_locale,
    )


def build_http_server(config: CatalogConfig) -> tuple[CatalogHttpServer, JsonStderrLogger]:
    logger = JsonStderrLogger()
    service = build_service(config)
    return CatalogHttpServer((config.http.host, config.http.port), service, logger), logger


def build_mcp_server(config: CatalogConfig) -> CatalogMcpServer:
    service = build_service(config)
    return CatalogMcpServer(service, cache_ttl_ms=config.mcp.cache_ttl_ms, cache_scope=config.mcp.cache_scope)
