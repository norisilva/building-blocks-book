"""Outbound ports for catalog."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from catalog.domain.models import CatalogSnapshot


class CatalogRepository(Protocol):
    def load_snapshot(self) -> CatalogSnapshot: ...

    def read_contract(self, block_dir: Path, relative_path: str) -> dict[str, Any]: ...


class StructuredLogger(Protocol):
    def log(self, level: str, message: str, **fields: Any) -> None: ...
