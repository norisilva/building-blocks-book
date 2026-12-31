"""Domain errors for ingestion."""

from __future__ import annotations


class IngestionDomainError(Exception):
    """Base domain error."""


class MappingError(IngestionDomainError):
    """Raised when a required source path is missing or a transform fails."""


class TransportError(IngestionDomainError):
    """Raised on temporary transport failures."""


class TransportConfigurationError(TransportError):
    """Raised when the transport refuses the worker itself: access denied, missing resource, bad mapping."""


class PermanentTransportError(IngestionDomainError):
    """Raised when the transport rejects the content of a message; retrying the same content cannot succeed."""


class SubscriptionMissingError(TransportError):
    """Raised when subscription must be re-created on transport."""


class DestinationUnavailableError(IngestionDomainError):
    """Raised when product destination fails temporarily."""


class DestinationRejectedError(IngestionDomainError):
    """Raised when product destination permanently rejects an event with 422."""


class IdempotencyError(IngestionDomainError):
    """Base error for idempotency client operations."""


class IdempotencyUnavailableError(IdempotencyError):
    """Raised when idempotency service cannot be reached or returns 5xx."""


class IdempotencyRejectedError(IdempotencyError):
    """Raised when idempotency service rejects a request with 4xx."""
