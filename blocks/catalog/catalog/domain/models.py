"""Domain models for block descriptors and catalog snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_LOCALES = ("en", "pt-BR")


@dataclass(frozen=True)
class RejectedDescriptor:
    """file_path is the absolute location, for logs only; file is what may be published."""

    file_path: str
    reason: str
    file: str


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    descriptor: dict[str, Any]
    block_dir: Path


@dataclass(frozen=True)
class CatalogSnapshot:
    entries: dict[str, CatalogEntry]
    rejected: list[RejectedDescriptor] = field(default_factory=list)
    allowed_shapes: tuple[str, ...] = (
        "network-service",
        "event-driven-capability",
        "runtime-coupled-component",
    )
