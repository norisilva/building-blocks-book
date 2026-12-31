"""Catalog application service handling discovery, localization, and reload policy."""

from __future__ import annotations

import threading
import time
from typing import Any

from catalog import BLOCK_NAME, VERSION
from catalog.domain.errors import (
    BlockNotFoundError,
    ContractUnavailableError,
    InvalidLocaleError,
    InvalidShapeError,
)
from catalog.domain.models import SUPPORTED_LOCALES, CatalogSnapshot
from catalog.domain.search import SearchStrategy, tokenize
from catalog.ports.outbound import CatalogRepository

SUMMARY_FIELDS = ("name", "title", "version", "status", "shape", "purpose")


class CatalogService:
    def __init__(
        self,
        repository: CatalogRepository,
        search_strategy: SearchStrategy,
        min_term_length: int = 3,
        stopwords: frozenset[str] = frozenset(),
        reload_mode: str = "startup",
        reload_ttl_seconds: float = 60.0,
        default_locale: str = "en",
        clock=time.monotonic,
    ) -> None:
        self._repository = repository
        self._search_strategy = search_strategy
        self._min_term_length = min_term_length
        self._stopwords = stopwords
        self._reload_mode = reload_mode
        self._reload_ttl = reload_ttl_seconds
        self._default_locale = default_locale
        self._clock = clock
        self._lock = threading.Lock()
        self._queries = 0
        self._snapshot = self._repository.load_snapshot()
        self._loaded_at = self._clock()

    def _current_snapshot(self) -> CatalogSnapshot:
        with self._lock:
            if self._reload_mode == "on_demand":
                self._snapshot = self._repository.load_snapshot()
                self._loaded_at = self._clock()
            elif self._reload_mode == "ttl" and (self._clock() - self._loaded_at) >= self._reload_ttl:
                self._snapshot = self._repository.load_snapshot()
                self._loaded_at = self._clock()
            return self._snapshot

    def search(self, query: str = "", shape: str | None = None, locale: str | None = None) -> list[dict[str, Any]]:
        resolved_locale = self.resolve_locale(locale)
        snapshot = self._current_snapshot()
        self._count_query()
        if shape is not None and shape not in snapshot.allowed_shapes:
            raise InvalidShapeError(f"Unsupported shape {shape}")
        terms = tokenize(query, self._min_term_length, self._stopwords)
        ranked: list[tuple[float, str]] = []
        for name, entry in snapshot.entries.items():
            if shape is not None and entry.descriptor.get("shape") != shape:
                continue
            score = self._search_strategy.score(entry, terms) if terms else 1.0
            if score > 0 or not terms:
                ranked.append((-score, name))
        return [
            _summarize(snapshot.entries[name].descriptor, resolved_locale)
            for _, name in sorted(ranked)
        ]

    def describe(self, name: str, locale: str | None = None) -> dict[str, Any]:
        resolved_locale = self.resolve_locale(locale)
        snapshot = self._current_snapshot()
        self._count_query()
        entry = snapshot.entries.get(name)
        if entry is None:
            raise BlockNotFoundError(name)
        return _localize_descriptor(entry.descriptor, resolved_locale)

    def get_contract(self, name: str, contract_name: str) -> dict[str, Any]:
        snapshot = self._current_snapshot()
        self._count_query()
        entry = snapshot.entries.get(name)
        if entry is None:
            raise BlockNotFoundError(name)
        contracts = {c["name"]: c["path"] for c in entry.descriptor.get("contracts", [])}
        if contract_name not in contracts:
            raise ContractUnavailableError(list(contracts))
        try:
            return self._repository.read_contract(entry.block_dir, contracts[contract_name])
        except (OSError, ValueError) as exc:
            raise ContractUnavailableError(list(contracts)) from exc

    def health(self) -> tuple[bool, dict[str, Any]]:
        snapshot = self._current_snapshot()
        with self._lock:
            queries = self._queries
        if not snapshot.entries:
            status = "unavailable"
            healthy = False
        elif snapshot.rejected:
            status = "degraded"
            healthy = True
        else:
            status = "ok"
            healthy = True
        return healthy, {
            "block": BLOCK_NAME,
            "version": VERSION,
            "status": status,
            "ready": True,
            "dependencies": {},
            "counters": {"queries": queries},
            "rejected": [{"file": r.file, "reason": r.reason} for r in snapshot.rejected],
        }

    def resolve_locale(self, locale: str | None) -> str:
        """Return the locale to answer in; None means the configured default."""
        if locale is None:
            return self._default_locale
        if locale not in SUPPORTED_LOCALES:
            raise InvalidLocaleError(f"Unsupported locale; use one of {', '.join(SUPPORTED_LOCALES)}")
        return locale

    def allowed_shapes(self) -> tuple[str, ...]:
        return self._current_snapshot().allowed_shapes

    def _count_query(self) -> None:
        with self._lock:
            self._queries += 1


def _localize_descriptor(descriptor: dict[str, Any], locale: str) -> dict[str, Any]:
    if locale == "en":
        return dict(descriptor)
    i18n = descriptor.get("i18n", {})
    overlay = i18n.get(locale) if isinstance(i18n, dict) else None
    if not isinstance(overlay, dict):
        return dict(descriptor)
    merged = dict(descriptor)
    for key in ("title", "purpose", "when_to_use", "when_not_to_use", "keywords"):
        if key in overlay:
            merged[key] = overlay[key]
    return merged


def _summarize(descriptor: dict[str, Any], locale: str) -> dict[str, Any]:
    localized = _localize_descriptor(descriptor, locale)
    return {field: localized[field] for field in SUMMARY_FIELDS if field in localized}
