"""Validation of a CloudEvents 1.0 envelope in the JSON format."""

from __future__ import annotations

import base64
import binascii
import re
from datetime import datetime
from typing import Any

REQUIRED_STRING_ATTRIBUTES = ("specversion", "id", "source", "type")
OPTIONAL_STRING_ATTRIBUTES = (
    "datacontenttype",
    "dataschema",
    "subject",
    "correlationid",
    "traceparent",
    "sourcetopic",
    "sourceid",
)
TIMESTAMP_ATTRIBUTES = ("time", "receivedat")
JSON_FORMAT_MEMBERS = frozenset({"data", "data_base64"})
ATTRIBUTE_NAME_PATTERN = re.compile(r"[a-z0-9]{1,20}")
RFC3339_PATTERN = re.compile(
    r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
)


class InvalidEventError(ValueError):
    """Raised when an event is not a valid CloudEvents 1.0 envelope."""


def validate_event(event: Any) -> None:
    if not isinstance(event, dict):
        raise InvalidEventError("Event body must be a JSON object.")
    _check_attribute_names(event)
    for name in REQUIRED_STRING_ATTRIBUTES:
        if not isinstance(event.get(name), str) or not event[name]:
            raise InvalidEventError(f"Missing required string attribute {name}.")
    if event["specversion"] != "1.0":
        raise InvalidEventError("Attribute specversion must be 1.0.")
    _check_optional_attributes(event)


def _check_attribute_names(event: dict[str, Any]) -> None:
    for name in event:
        if name not in JSON_FORMAT_MEMBERS and not ATTRIBUTE_NAME_PATTERN.fullmatch(name):
            raise InvalidEventError(
                f"Attribute name {name[:40]!a} must be 1 to 20 lowercase letters or digits."
            )


def _check_optional_attributes(event: dict[str, Any]) -> None:
    for name in OPTIONAL_STRING_ATTRIBUTES:
        if name in event and not isinstance(event[name], str):
            raise InvalidEventError(f"Attribute {name} must be a string.")
    for name in TIMESTAMP_ATTRIBUTES:
        if name in event and not is_rfc3339(event[name]):
            raise InvalidEventError(f"Attribute {name} must be an RFC 3339 timestamp.")
    deliveries = event.get("deliveries", 1)
    if isinstance(deliveries, bool) or not isinstance(deliveries, int) or deliveries < 1:
        raise InvalidEventError("Attribute deliveries must be an integer of at least 1.")
    if not isinstance(event.get("dedupverified", False), bool):
        raise InvalidEventError("Attribute dedupverified must be a boolean.")
    if "data_base64" in event:
        _check_binary_data(event)


def _check_binary_data(event: dict[str, Any]) -> None:
    if "data" in event:
        raise InvalidEventError("Members data and data_base64 cannot be used together.")
    encoded = event["data_base64"]
    if not isinstance(encoded, str):
        raise InvalidEventError("Member data_base64 must be a string.")
    try:
        base64.b64decode(encoded.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error):
        raise InvalidEventError("Member data_base64 must be valid base64.") from None


def is_rfc3339(value: Any) -> bool:
    match = RFC3339_PATTERN.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return False
    date, hours_minutes, seconds = match.groups()
    plain_seconds = "59" if seconds == "60" else seconds  # leap second
    try:
        datetime.strptime(f"{date}T{hours_minutes}:{plain_seconds}", "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True
