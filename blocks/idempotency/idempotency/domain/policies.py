"""Customizable domain policies for key formatting and TTL bounds."""

from __future__ import annotations

import re
from dataclasses import dataclass

from idempotency.domain.errors import InvalidKeyError, InvalidTtlError


@dataclass(frozen=True)
class KeyPolicy:
    pattern: str = r"^[A-Za-z0-9._:-]+$"
    max_length: int = 200
    namespace_prefix: str = ""

    def validate_and_qualify(self, raw_key: str) -> str:
        if not isinstance(raw_key, str) or not raw_key or len(raw_key) > self.max_length:
            raise InvalidKeyError("Key length violates configured key policy.")
        if not re.fullmatch(self.pattern, raw_key):
            raise InvalidKeyError("Key format violates configured pattern.")
        return f"{self.namespace_prefix}{raw_key}" if self.namespace_prefix else raw_key


@dataclass(frozen=True)
class TtlPolicy:
    default_lease_seconds: float = 60.0
    min_lease_seconds: float = 0.1
    max_lease_seconds: float = 3600.0
    default_retention_seconds: float = 86400.0
    min_retention_seconds: float = 1.0
    max_retention_seconds: float = 2592000.0

    def resolve(
        self,
        lease_seconds: float | None,
        retention_seconds: float | None,
    ) -> tuple[float, float]:
        lease = self.default_lease_seconds if lease_seconds is None else lease_seconds
        retention = self.default_retention_seconds if retention_seconds is None else retention_seconds
        if isinstance(lease, bool) or not isinstance(lease, (int, float)):
            raise InvalidTtlError("lease_seconds must be a number.")
        if isinstance(retention, bool) or not isinstance(retention, (int, float)):
            raise InvalidTtlError("retention_seconds must be a number.")
        # Compared before any conversion: an integer too large for a float is simply out of range.
        if not self.min_lease_seconds <= lease <= self.max_lease_seconds:
            raise InvalidTtlError(
                f"lease_seconds must be between {self.min_lease_seconds} and {self.max_lease_seconds}."
            )
        if not self.min_retention_seconds <= retention <= self.max_retention_seconds:
            raise InvalidTtlError(
                f"retention_seconds must be between {self.min_retention_seconds} and {self.max_retention_seconds}."
            )
        return float(lease), float(retention)
