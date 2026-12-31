"""Use cases orchestrating idempotency policies and repository ports."""

from __future__ import annotations

import hashlib
import threading
from typing import Any

from idempotency import BLOCK_NAME, VERSION
from idempotency.domain.errors import MissingOwnerError, StorageUnavailableError
from idempotency.domain.models import KeyRecord, KeyStatus, ReservationResult
from idempotency.domain.policies import KeyPolicy, TtlPolicy
from idempotency.ports.outbound import KeyRepository, StructuredLogger


class IdempotencyService:
    """Application service independent from HTTP and concrete storage engines."""

    def __init__(
        self,
        repository: KeyRepository,
        key_policy: KeyPolicy,
        ttl_policy: TtlPolicy,
        logger: StructuredLogger,
        hash_algorithm: str = "sha256",
    ) -> None:
        self._repository = repository
        self._key_policy = key_policy
        self._ttl_policy = ttl_policy
        self._logger = logger
        self._hash_algorithm = hash_algorithm
        self._lock = threading.Lock()
        self._counters = {
            "reservations": 0,
            "duplicates": 0,
            "completions": 0,
            "releases": 0,
        }

    def reserve(
        self,
        raw_key: str,
        lease_seconds: float | None = None,
        retention_seconds: float | None = None,
    ) -> ReservationResult:
        qualified_key = self._key_policy.validate_and_qualify(raw_key)
        lease, retention = self._ttl_policy.resolve(lease_seconds, retention_seconds)
        result = self._repository.reserve(qualified_key, lease, retention)
        digest = self._key_digest(qualified_key)
        if result.created:
            self._inc("reservations")
            self._logger.log("info", "key reserved", key_digest=digest)
        elif result.record.status is KeyStatus.COMPLETED:
            self._inc("duplicates")
            self._logger.log("info", "key already completed", key_digest=digest)
        else:
            self._inc("duplicates")
            self._logger.log("info", "key in progress", key_digest=digest)
        return result

    def complete(self, raw_key: str, owner: str | None) -> bool:
        qualified_key = self._key_policy.validate_and_qualify(raw_key)
        if not isinstance(owner, str) or not owner:
            raise MissingOwnerError("Owner token received on reservation is required.")
        changed = self._repository.complete(qualified_key, owner)
        if changed:
            self._inc("completions")
            self._logger.log("info", "key completed", key_digest=self._key_digest(qualified_key))
        return changed

    def release(self, raw_key: str, owner: str | None) -> bool:
        qualified_key = self._key_policy.validate_and_qualify(raw_key)
        if not isinstance(owner, str) or not owner:
            raise MissingOwnerError("Owner token received on reservation is required.")
        released = self._repository.release(qualified_key, owner)
        if released:
            self._inc("releases")
            self._logger.log("info", "key released", key_digest=self._key_digest(qualified_key))
        return released

    def get(self, raw_key: str) -> KeyRecord:
        qualified_key = self._key_policy.validate_and_qualify(raw_key)
        return self._repository.get(qualified_key)

    def health(self) -> tuple[bool, dict[str, Any]]:
        try:
            self._repository.check_health()
            healthy = True
            status = "ok"
        except StorageUnavailableError:
            healthy = False
            status = "unavailable"
        with self._lock:
            counters = dict(self._counters)
        return healthy, {
            "block": BLOCK_NAME,
            "version": VERSION,
            "status": status,
            "ready": healthy,
            "dependencies": {"storage": status},
            "counters": counters,
        }

    def _inc(self, counter: str) -> None:
        with self._lock:
            self._counters[counter] += 1

    def _key_digest(self, key: str) -> str:
        hasher = hashlib.new(self._hash_algorithm)
        hasher.update(key.encode("utf-8"))
        return hasher.hexdigest()[:12]
