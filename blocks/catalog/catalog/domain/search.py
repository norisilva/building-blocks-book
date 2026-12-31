"""Search strategies supporting bilingual English and Portuguese discovery."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Protocol

from catalog.domain.models import CatalogEntry

DEFAULT_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "para",
        "com",
        "que",
        "uma",
        "por",
        "dos",
        "das",
        "nos",
        "nas",
        "sem",
    }
)


class SearchStrategy(Protocol):
    def score(self, entry: CatalogEntry, terms: set[str]) -> float: ...


def normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def tokenize(query: str, min_term_length: int = 3, stopwords: frozenset[str] = DEFAULT_STOPWORDS) -> set[str]:
    words = re.findall(r"[^\W_]+", normalize_text(query))
    return {w for w in words if len(w) >= min_term_length and w not in stopwords}


def _field_text(descriptor: dict[str, Any], field_name: str) -> str:
    parts: list[str] = []
    root_val = descriptor.get(field_name)
    if isinstance(root_val, list):
        parts.extend(str(item) for item in root_val if isinstance(item, str))
    elif isinstance(root_val, str):
        parts.append(root_val)
    i18n = descriptor.get("i18n")
    if isinstance(i18n, dict):
        for loc_data in i18n.values():
            if not isinstance(loc_data, dict):
                continue
            loc_val = loc_data.get(field_name)
            if isinstance(loc_val, list):
                parts.extend(str(item) for item in loc_val if isinstance(item, str))
            elif isinstance(loc_val, str):
                parts.append(loc_val)
    return normalize_text(" ".join(parts))


class TermFrequencySearchStrategy:
    """Scores descriptors by matched query term count across indexed fields and i18n sections."""

    def __init__(self, indexed_fields: tuple[str, ...]) -> None:
        self._fields = indexed_fields

    def score(self, entry: CatalogEntry, terms: set[str]) -> float:
        haystack = " ".join(_field_text(entry.descriptor, f) for f in self._fields)
        return float(sum(1 for term in terms if term in haystack))


class WeightedFieldsSearchStrategy:
    """Scores descriptors using customizable weights per field across canonical and localized text."""

    def __init__(self, field_weights: dict[str, float]) -> None:
        self._weights = field_weights

    def score(self, entry: CatalogEntry, terms: set[str]) -> float:
        total = 0.0
        for field_name, weight in self._weights.items():
            haystack = _field_text(entry.descriptor, field_name)
            matches = sum(1 for term in terms if term in haystack)
            total += matches * weight
        return total
