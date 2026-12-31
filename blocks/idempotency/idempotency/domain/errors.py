"""Domain exceptions for idempotency."""

from __future__ import annotations


class IdempotencyDomainError(Exception):
    """Base domain error."""


class InvalidKeyError(IdempotencyDomainError):
    """Raised when a key violates the configured key policy."""


class InvalidTtlError(IdempotencyDomainError):
    """Raised when lease or retention durations violate configured TTL bounds."""


class MissingOwnerError(IdempotencyDomainError):
    """Raised when owner token is absent or empty."""


class KeyNotFoundError(IdempotencyDomainError):
    """Raised when key does not exist or has expired."""


class OwnerMismatchError(IdempotencyDomainError):
    """Raised when caller owner does not match the lease owner."""


class AlreadyCompletedError(IdempotencyDomainError):
    """Raised when attempting to release a completed key."""


class StorageUnavailableError(IdempotencyDomainError):
    """Raised when backing key repository is unavailable."""


class StorageConfigurationError(StorageUnavailableError):
    """Raised when the repository rejects requests until an operator fixes access, names or dependencies."""
