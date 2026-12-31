"""Domain errors for catalog."""

from __future__ import annotations


class CatalogDomainError(Exception):
    """Base catalog domain error."""


class InvalidDescriptorError(CatalogDomainError):
    """Raised when a block.json descriptor fails schema checks."""


class BlockNotFoundError(CatalogDomainError):
    """Raised when a block name does not exist in catalog."""


class ContractUnavailableError(CatalogDomainError):
    """Raised when a contract is not declared or cannot be read."""

    def __init__(self, declared_contracts: list[str]) -> None:
        super().__init__("Contract unavailable.")
        self.declared_contracts = declared_contracts


class InvalidShapeError(CatalogDomainError):
    """Raised when a requested block shape filter is unknown."""


class InvalidLocaleError(CatalogDomainError):
    """Raised when a requested locale is not one the catalog can answer in."""
