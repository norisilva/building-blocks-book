"""Domain errors for distributor."""

from __future__ import annotations


class DistributorDomainError(Exception):
    """Base domain error."""


class ProjectionError(DistributorDomainError):
    """Raised when an event cannot be projected and retrying will not fix it."""


class TransportError(DistributorDomainError):
    """Raised on temporary transport failures that a later retry can fix."""


class TransportConfigurationError(TransportError):
    """Raised when the transport refuses the call until an operator fixes access or configuration."""


class PermanentTransportError(DistributorDomainError):
    """Raised when the broker rejects the content of one event and retrying will not fix it."""


class NoSubscriberError(DistributorDomainError):
    """Raised when publishing to a target topic yields zero subscribers under reject policy."""
