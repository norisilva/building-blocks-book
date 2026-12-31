"""Domain errors for communication."""

from __future__ import annotations


class CommunicationDomainError(Exception):
    """Base domain error."""


class TemplateRenderError(CommunicationDomainError):
    """Raised when an event cannot render a channel template."""


class DispatchTooLargeError(CommunicationDomainError):
    """Raised when a rendered dispatch exceeds the transport message size limit."""


class TransportError(CommunicationDomainError):
    """Raised on transient transport failures: retrying later may succeed."""


class TransportConfigurationError(TransportError):
    """Raised when the transport refuses the call because of wiring or permissions."""


class PermanentTransportError(CommunicationDomainError):
    """Raised when the broker rejects the message content: retrying cannot succeed."""


class NoSubscriberError(CommunicationDomainError):
    """Raised when output topic has zero subscribers under reject policy."""
