"""Builder Pattern for deterministic CloudEvents 1.0 stamping and W3C traceparent."""

from __future__ import annotations

import json
import re
import secrets
import uuid
from datetime import datetime
from typing import Any

from ingestion import BLOCK_NAME
from ingestion.domain.errors import MappingError
from ingestion.domain.mapper import MISSING, apply_mapping, extract_path, mapped_value_for_path

TRACEPARENT_RE = re.compile(r"^00-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-([0-9a-f]{2})$")


def deterministic_id(role: str, source_origin: str, origin_id: str, *extras: str) -> str:
    payload = json.dumps([role, source_origin, origin_id, *extras], ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, payload))


def continue_traceparent(raw: Any, hex_generator=secrets.token_hex) -> str:
    match = TRACEPARENT_RE.fullmatch(raw) if isinstance(raw, str) else None
    trace_id, flags = match.groups() if match else (hex_generator(16), "01")
    return f"00-{trace_id}-{hex_generator(8)}-{flags}"


def _valid_utf8_str(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _subject_from_path(path: str, mapping: dict[str, Any], mapped: dict[str, Any], raw_event: dict[str, Any]) -> str:
    """Transformed value of the mapping field that reads ``path``; the source value when no field reads it."""
    value = mapped_value_for_path(mapping, mapped, path)
    if value is MISSING:
        value = extract_path(path, raw_event)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not _valid_utf8_str(value) or not value.strip():
        raise MappingError(f"subject path {path} missing or not a non-empty text")
    return value


class CloudEventBuilder:
    """Constructs canonical inbound and derived outbound CloudEvents envelopes."""

    def __init__(self, subscription: str, hex_generator=secrets.token_hex) -> None:
        self._subscription = subscription
        self._source = f"urn:block:{BLOCK_NAME}:{subscription}"
        self._hex = hex_generator

    def build_canonical(
        self,
        raw_event: dict[str, Any],
        deliveries: int,
        input_cfg: dict[str, Any],
        received_at: datetime,
        now: datetime,
    ) -> dict[str, Any]:
        if not isinstance(raw_event, dict) or not isinstance(raw_event.get("data"), dict):
            raise MappingError("source event must be an object with object data")
        for attr in ("id", "source", "type"):
            if not _valid_utf8_str(raw_event.get(attr)):
                raise MappingError(f"source event missing valid attribute {attr}")
        mapped = apply_mapping(input_cfg["mapping"], raw_event)
        origin_source, origin_id = raw_event["source"], raw_event["id"]
        corr = raw_event.get("correlationid")
        envelope: dict[str, Any] = {
            "specversion": "1.0",
            "id": deterministic_id("canonical", origin_source, origin_id, self._subscription, input_cfg["topic"]),
            "source": self._source,
            "type": input_cfg["event_type"],
            "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "datacontenttype": "application/json",
            "correlationid": corr if _valid_utf8_str(corr) else deterministic_id("correlation", origin_source, origin_id),
            "traceparent": continue_traceparent(raw_event.get("traceparent"), self._hex),
            "sourcetopic": input_cfg["topic"],
            "sourceid": origin_id,
            "receivedat": received_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "deliveries": deliveries,
            "data": mapped,
        }
        subject_path = input_cfg.get("subject")
        if subject_path:
            envelope["subject"] = _subject_from_path(subject_path, input_cfg["mapping"], mapped, raw_event)
        elif _valid_utf8_str(raw_event.get("subject")):
            envelope["subject"] = raw_event["subject"]
        return envelope

    def build_output(
        self,
        canonical_event: dict[str, Any],
        response_data: dict[str, Any],
        output_event_type: str,
        now: datetime,
    ) -> dict[str, Any]:
        derived: dict[str, Any] = {
            "specversion": "1.0",
            "id": deterministic_id("output", canonical_event["source"], canonical_event["id"]),
            "source": self._source,
            "type": output_event_type,
            "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "datacontenttype": "application/json",
            "correlationid": canonical_event["correlationid"],
            "traceparent": continue_traceparent(canonical_event.get("traceparent"), self._hex),
            "sourcetopic": canonical_event["sourcetopic"],
            "sourceid": canonical_event["sourceid"],
            "data": response_data,
        }
        for opt in ("subject", "dedupverified"):
            if opt in canonical_event:
                derived[opt] = canonical_event[opt]
        return derived
