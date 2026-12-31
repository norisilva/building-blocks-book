"""Optional AWS DynamoDB outbound adapter consuming the Terraform-provisioned table.

Every write is a single conditional request, so the table decides races. A rejected
condition returns the competing item (ALL_OLD) and that item explains the rejection.
"""

from __future__ import annotations

import math
import secrets
import time
from typing import Any

from idempotency.domain.errors import (
    AlreadyCompletedError,
    KeyNotFoundError,
    OwnerMismatchError,
    StorageConfigurationError,
    StorageUnavailableError,
)
from idempotency.domain.models import KeyRecord, KeyStatus, ReservationResult

RESERVE_ATTEMPTS = 3
CONDITIONAL_FAILURE = "ConditionalCheckFailedException"
CONFIGURATION_ERROR_CODES = frozenset(
    {
        "AccessDeniedException",
        "ExpiredTokenException",
        "InvalidSignatureException",
        "MissingAuthenticationTokenException",
        "ResourceNotFoundException",
        "UnrecognizedClientException",
        "ValidationException",
    }
)
LEASE_HELD_BY_OWNER = "#ow = :owner AND #st = :in_progress AND #ttl > :now"
EMULATOR_CREDENTIAL = "local-emulator"


class DynamoDbKeyRepository:
    """Connects idempotency domain port to the DynamoDB table created by terraform/."""

    def __init__(
        self,
        table_name: str,
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        hash_key_name: str = "key",
        ttl_attribute_name: str = "expires_at",
        clock=time.time,
        client: Any = None,
        local_emulator: bool = False,
    ) -> None:
        self._table_name = table_name
        self._hash_key = hash_key_name
        self._ttl_attr = ttl_attribute_name
        self._clock = clock
        self._client = client if client is not None else _build_client(region, endpoint_url, local_emulator)

    def reserve(self, key: str, lease_seconds: float, retention_seconds: float) -> ReservationResult:
        for _ in range(RESERVE_ATTEMPTS):
            result = self._try_reserve(key, lease_seconds, retention_seconds)
            if result is not None:
                return result
        raise StorageUnavailableError("dynamodb reservation kept racing with an item that vanished")

    def complete(self, key: str, owner: str) -> bool:
        record = self.get(key)
        if record.owner != owner:
            raise OwnerMismatchError("Owner does not match active lease.")
        if record.status is KeyStatus.COMPLETED:
            return False
        now = self._clock()
        new_expiry = int(math.ceil(now + record.retention_seconds))
        try:
            self._client.update_item(
                TableName=self._table_name,
                Key=self._key(key),
                UpdateExpression="SET #st = :completed, #ttl = :exp",
                ConditionExpression=LEASE_HELD_BY_OWNER,
                ExpressionAttributeNames=self._lease_names(),
                ExpressionAttributeValues={
                    **_lease_values(owner, now),
                    ":completed": {"S": KeyStatus.COMPLETED.value},
                    ":exp": {"N": str(new_expiry)},
                },
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except Exception as exc:
            current = self._record_behind_rejection(key, exc, now)
            if current is None:
                raise KeyNotFoundError("Key expired.") from exc
            if current.owner != owner:
                raise OwnerMismatchError("Owner does not match active lease.") from exc
            if current.status is KeyStatus.COMPLETED:
                return False
            raise _unexplained_rejection() from exc
        return True

    def release(self, key: str, owner: str) -> bool:
        now = self._clock()
        try:
            self._client.delete_item(
                TableName=self._table_name,
                Key=self._key(key),
                ConditionExpression=LEASE_HELD_BY_OWNER,
                ExpressionAttributeNames=self._lease_names(),
                ExpressionAttributeValues=_lease_values(owner, now),
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except Exception as exc:
            current = self._record_behind_rejection(key, exc, now)
            if current is None:
                return False
            if current.status is KeyStatus.COMPLETED:
                raise AlreadyCompletedError("Completed keys cannot be released.") from exc
            if current.owner != owner:
                raise OwnerMismatchError("Owner does not match active lease.") from exc
            raise _unexplained_rejection() from exc
        return True

    def get(self, key: str) -> KeyRecord:
        record = self._active_record(key, self._read_item(key), self._clock())
        if record is None:
            raise KeyNotFoundError("Key not found.")
        return record

    def check_health(self) -> None:
        try:
            self._client.describe_table(TableName=self._table_name)
        except Exception as exc:
            raise _translate(exc) from exc

    def _try_reserve(self, key: str, lease_seconds: float, retention_seconds: float) -> ReservationResult | None:
        """Returns None when the put lost to an item that no longer exists, so the caller retries."""
        now = self._clock()
        expires_at = int(math.ceil(now + lease_seconds))
        owner = secrets.token_hex(16)
        try:
            self._client.put_item(
                TableName=self._table_name,
                Item={
                    self._hash_key: {"S": key},
                    "status": {"S": KeyStatus.IN_PROGRESS.value},
                    "owner": {"S": owner},
                    self._ttl_attr: {"N": str(expires_at)},
                    "retention_seconds": {"N": str(retention_seconds)},
                },
                ConditionExpression="attribute_not_exists(#k) OR #ttl <= :now",
                ExpressionAttributeNames={"#k": self._hash_key, "#ttl": self._ttl_attr},
                ExpressionAttributeValues={":now": _epoch(now)},
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except Exception as exc:
            holder = self._record_behind_rejection(key, exc, now)
            if holder is None:
                return None
            return ReservationResult(record=holder, created=False, remaining_seconds=max(0.0, holder.expires_at - now))
        record = KeyRecord(
            key=key,
            status=KeyStatus.IN_PROGRESS,
            owner=owner,
            expires_at=float(expires_at),
            retention_seconds=retention_seconds,
        )
        return ReservationResult(record=record, created=True, remaining_seconds=record.expires_at - now)

    def _record_behind_rejection(self, key: str, exc: Exception, now: float) -> KeyRecord | None:
        """Active record that made a conditional write fail; any other failure is re-raised translated."""
        if _error_code(exc) != CONDITIONAL_FAILURE:
            raise _translate(exc) from exc
        item = exc.response.get("Item") or self._read_item(key)  # type: ignore[attr-defined]
        return self._active_record(key, item, now)

    def _read_item(self, key: str) -> dict[str, Any] | None:
        try:
            response = self._client.get_item(TableName=self._table_name, Key=self._key(key), ConsistentRead=True)
        except Exception as exc:
            raise _translate(exc) from exc
        return response.get("Item")

    def _active_record(self, key: str, item: dict[str, Any] | None, now: float) -> KeyRecord | None:
        if not item:
            return None
        try:
            record = KeyRecord(
                key=key,
                status=KeyStatus(item["status"]["S"]),
                owner=item["owner"]["S"],
                expires_at=float(item[self._ttl_attr]["N"]),
                retention_seconds=float(item["retention_seconds"]["N"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise StorageConfigurationError("dynamodb item lacks the attributes written by this block") from exc
        return record if record.expires_at > now else None

    def _key(self, key: str) -> dict[str, Any]:
        return {self._hash_key: {"S": key}}

    def _lease_names(self) -> dict[str, str]:
        return {"#ow": "owner", "#st": "status", "#ttl": self._ttl_attr}


def _build_client(region: str, endpoint_url: str | None, local_emulator: bool) -> Any:
    try:
        import boto3
    except ImportError as exc:
        raise StorageConfigurationError("boto3 is required for the dynamodb backend") from exc
    kwargs: dict[str, Any] = {"region_name": region}
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    if local_emulator:
        kwargs["aws_access_key_id"] = EMULATOR_CREDENTIAL
        kwargs["aws_secret_access_key"] = EMULATOR_CREDENTIAL
    return boto3.client("dynamodb", **kwargs)


def _lease_values(owner: str, now: float) -> dict[str, Any]:
    return {
        ":owner": {"S": owner},
        ":in_progress": {"S": KeyStatus.IN_PROGRESS.value},
        ":now": _epoch(now),
    }


def _epoch(now: float) -> dict[str, str]:
    """Expiry is stored as whole seconds rounded up, so comparing with the floor of now is exact."""
    return {"N": str(int(now))}


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        if isinstance(error, dict):
            return str(error.get("Code", ""))
    return ""


def _translate(exc: Exception) -> StorageUnavailableError:
    """Maps a provider failure to a domain error without copying the provider message."""
    code = _error_code(exc)
    if code in CONFIGURATION_ERROR_CODES:
        return StorageConfigurationError(f"dynamodb refused the request, fix access or table settings ({code})")
    return StorageUnavailableError(f"dynamodb unavailable ({code or type(exc).__name__})")


def _unexplained_rejection() -> StorageUnavailableError:
    return StorageUnavailableError("dynamodb rejected a conditional write that the stored item does not explain")
