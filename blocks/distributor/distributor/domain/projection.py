"""Declarative projection mapper, Specification rules, and CloudEvent derivation."""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import uuid
from datetime import datetime
from typing import Any, Callable

from distributor import BLOCK_NAME
from distributor.domain.errors import ProjectionError
from distributor.domain.regex_safety import MAX_REGEX_INPUT_CHARS, regex_rejection

PATH_RE = re.compile(r"^[$@](\.[A-Za-z0-9_-]+)+$")
FIELD_RE = re.compile(r"^[A-Za-z0-9_-]+$")
TRACEPARENT_RE = re.compile(r"^00-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-([0-9a-f]{2})$")
TEMPLATE_VAR_RE = re.compile(r"\{\{([^}]+)\}\}")
MISSING = object()
MAX_EVENT_BYTES = 262144
LEAF_OPS = {"eq", "neq", "in", "not_in", "exists", "gt", "gte", "lt", "lte", "regex"}


def _t_trim(v: Any) -> Any:
    return v.strip() if isinstance(v, str) else v


def _t_lower(v: Any) -> Any:
    return v.lower() if isinstance(v, str) else v


def _t_upper(v: Any) -> Any:
    return v.upper() if isinstance(v, str) else v


def _t_int(v: Any) -> Any:
    if isinstance(v, bool):
        raise ProjectionError("cannot convert bool to int")
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ProjectionError("failed to convert value to int") from exc


def _t_float(v: Any) -> Any:
    if isinstance(v, bool):
        raise ProjectionError("cannot convert bool to float")
    try:
        return float(v)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ProjectionError("failed to convert value to float") from exc


def _t_str(v: Any) -> Any:
    return "" if v is None else str(v)


def _t_hash(v: Any) -> Any:
    return None if v is None else hashlib.sha256(str(v).encode("utf-8")).hexdigest()


def _t_mask(v: Any) -> Any:
    if not isinstance(v, str) or len(v) <= 4:
        return "****" if isinstance(v, str) else v
    return "*" * (len(v) - 4) + v[-4:]


TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "trim": _t_trim,
    "lower": _t_lower,
    "upper": _t_upper,
    "to_int": _t_int,
    "to_float": _t_float,
    "to_string": _t_str,
    "hash_sha256": _t_hash,
    "mask": _t_mask,
}


def is_valid_path(value: Any) -> bool:
    return isinstance(value, str) and PATH_RE.fullmatch(value) is not None


def extract_path(path: str, event: dict[str, Any]) -> Any:
    root, *keys = path.split(".")
    cur: Any = event.get("data", MISSING) if root == "$" else event
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return MISSING
        cur = cur[key]
    return cur


def json_equals(a: Any, b: Any) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equals(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equals(a[k], b[k]) for k in a)
    return a == b


def matches_specification(spec: dict[str, Any] | None, event: dict[str, Any]) -> bool:
    if spec is None:
        return True
    if "all" in spec:
        return all(matches_specification(c, event) for c in spec["all"])
    if "any" in spec:
        return any(matches_specification(c, event) for c in spec["any"])
    if "not" in spec:
        return not matches_specification(spec["not"], event)
    val = extract_path(spec["path"], event)
    if "exists" in spec:
        return (val is not MISSING) is bool(spec["exists"])
    if val is MISSING:
        return False
    if "eq" in spec:
        return json_equals(val, spec["eq"])
    if "neq" in spec:
        return not json_equals(val, spec["neq"])
    if "in" in spec:
        return any(json_equals(val, i) for i in spec["in"])
    if "not_in" in spec:
        return not any(json_equals(val, i) for i in spec["not_in"])
    if "regex" in spec:
        return isinstance(val, str) and len(val) <= MAX_REGEX_INPUT_CHARS and re.search(spec["regex"], val) is not None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    if "gt" in spec:
        return val > spec["gt"]
    if "gte" in spec:
        return val >= spec["gte"]
    if "lt" in spec:
        return val < spec["lt"]
    if "lte" in spec:
        return val <= spec["lte"]
    return False


def validate_specification(spec: Any, prefix: str = "when") -> str | None:
    """Returns the path of the first invalid node; an absent (null) specification is valid."""
    return None if spec is None else _validate_node(spec, prefix)


def _validate_node(spec: Any, prefix: str) -> str | None:
    if not isinstance(spec, dict) or not spec:
        return prefix
    for combinator in ("all", "any"):
        if set(spec) == {combinator} and isinstance(spec[combinator], list) and spec[combinator]:
            return _first_invalid(spec[combinator], f"{prefix}.{combinator}")
    if set(spec) == {"not"}:
        return _validate_node(spec["not"], f"{prefix}.not")
    return _validate_leaf(spec, prefix)


def _first_invalid(children: list[Any], prefix: str) -> str | None:
    for index, child in enumerate(children):
        err = _validate_node(child, f"{prefix}[{index}]")
        if err:
            return err
    return None


def _validate_leaf(spec: dict[str, Any], prefix: str) -> str | None:
    ops = set(spec) - {"path"}
    if "path" not in spec or not is_valid_path(spec["path"]) or len(ops) != 1:
        return prefix
    op = next(iter(ops))
    if op not in LEAF_OPS:
        return f"{prefix}.{op}"
    if op in {"in", "not_in"} and not isinstance(spec[op], list):
        return f"{prefix}.{op}"
    if op == "exists" and not isinstance(spec[op], bool):
        return f"{prefix}.{op}"
    if op in {"gt", "gte", "lt", "lte"} and not _is_finite_number(spec[op]):
        return f"{prefix}.{op}"
    if op == "regex":
        rejection = regex_rejection(spec[op])
        return f"{prefix}.{op}: {rejection}" if rejection else None
    return None


def validate_mapping_schema(mapping: Any, prefix: str = "mapping") -> str | None:
    if not isinstance(mapping, dict) or not mapping:
        return prefix
    for field, spec in mapping.items():
        if not isinstance(field, str) or not FIELD_RE.fullmatch(field):
            return f"{prefix}.{field}"
        if not _valid_leaf(spec):
            if isinstance(spec, dict) and not any(k.startswith("$") for k in spec):
                nested = validate_mapping_schema(spec, f"{prefix}.{field}")
                if nested:
                    return nested
            else:
                return f"{prefix}.{field}"
    return None


def _valid_leaf(spec: Any) -> bool:
    if isinstance(spec, str):
        return is_valid_path(spec)
    if not isinstance(spec, dict):
        return False
    keys = set(spec)
    if keys == {"$const"}:
        return True
    if "$path" in keys and keys <= {"$path", "$default", "$transforms"}:
        return is_valid_path(spec["$path"]) and _valid_transforms(spec.get("$transforms", []))
    if "$coalesce" in keys and keys <= {"$coalesce", "$default", "$transforms"}:
        paths = spec["$coalesce"]
        return isinstance(paths, list) and bool(paths) and all(is_valid_path(p) for p in paths) and _valid_transforms(spec.get("$transforms", []))
    if "$concat" in keys and keys <= {"$concat", "$separator", "$transforms"}:
        items = spec["$concat"]
        return (
            isinstance(items, list)
            and bool(items)
            and isinstance(spec.get("$separator", ""), str)
            and _valid_transforms(spec.get("$transforms", []))
        )
    return False


def _valid_transforms(transforms: Any) -> bool:
    return isinstance(transforms, list) and all(isinstance(t, str) and t in TRANSFORMS for t in transforms)


def apply_mapping(mapping: dict[str, Any], event: dict[str, Any], use_null_on_missing: bool = False) -> dict[str, Any]:
    return {field: _resolve(spec, event, use_null_on_missing) for field, spec in mapping.items()}


def _apply_transforms(value: Any, transforms: list[str]) -> Any:
    cur = value
    for name in transforms:
        cur = TRANSFORMS[name](cur)
    return cur


def _resolve(spec: Any, event: dict[str, Any], use_null: bool) -> Any:
    if isinstance(spec, str):
        val = extract_path(spec, event)
        if val is MISSING:
            if use_null:
                return None
            raise ProjectionError(f"missing required path {spec}")
        return val
    if "$const" in spec:
        return spec["$const"]
    if "$coalesce" in spec:
        for path in spec["$coalesce"]:
            val = extract_path(path, event)
            if val is not MISSING and val is not None:
                return _apply_transforms(val, spec.get("$transforms", []))
        if "$default" in spec:
            return spec["$default"]
        if use_null:
            return None
        raise ProjectionError("coalesce paths all missing")
    if "$concat" in spec:
        sep = spec.get("$separator", "")
        parts: list[str] = []
        for item in spec["$concat"]:
            if isinstance(item, str) and is_valid_path(item):
                val = extract_path(item, event)
                if val is MISSING:
                    if use_null:
                        val = ""
                    else:
                        raise ProjectionError(f"missing concat path {item}")
                parts.append(str(val))
            else:
                parts.append(str(item))
        return _apply_transforms(sep.join(parts), spec.get("$transforms", []))
    if "$path" in spec:
        val = extract_path(spec["$path"], event)
        if val is MISSING:
            if "$default" in spec:
                return spec["$default"]
            if use_null:
                return None
            raise ProjectionError(f"missing required path {spec['$path']}")
        return _apply_transforms(val, spec.get("$transforms", []))
    return apply_mapping(spec, event, use_null)


def deterministic_id(role: str, source_origin: str, origin_id: str, *extras: str) -> str:
    payload = json.dumps([role, source_origin, origin_id, *extras], ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, payload))


def continue_traceparent(raw: Any, hex_gen=secrets.token_hex) -> str:
    match = TRACEPARENT_RE.fullmatch(raw) if isinstance(raw, str) else None
    trace_id, flags = match.groups() if match else (hex_gen(16), "01")
    return f"00-{trace_id}-{hex_gen(8)}-{flags}"


def _valid_str(val: Any) -> bool:
    if not isinstance(val, str) or not val:
        return False
    try:
        val.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def project_event(
    source_topic: str,
    origin: dict[str, Any],
    config: dict[str, Any],
    now: datetime,
    hex_gen=secrets.token_hex,
) -> list[tuple[dict[str, Any], str, dict[str, Any]]]:
    """Returns list of (target_cfg, resolved_topic, derived_cloudevent)."""
    if not isinstance(origin, dict) or not isinstance(origin.get("data"), dict):
        raise ProjectionError("event missing object data")
    for attr in ("id", "source", "type"):
        if not _valid_str(origin.get(attr)):
            raise ProjectionError(f"event missing valid attribute {attr}")

    results: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
    for target in config["targets"]:
        if not matches_specification(target.get("when"), origin):
            continue
        policy = target.get("on_missing_field", "dead_letter")
        try:
            data = apply_mapping(target["mapping"], origin, use_null_on_missing=(policy == "use_null"))
            topic = _resolve_target_topic(target, origin)
        except ProjectionError:
            if policy == "skip_target":
                continue
            raise
        src, eid = origin["source"], origin["id"]
        corr = origin.get("correlationid")
        derived: dict[str, Any] = {
            "specversion": "1.0",
            "id": deterministic_id("projection", src, eid, target["name"]),
            "source": f"urn:block:{BLOCK_NAME}:{config['subscription']}",
            "type": target["event_type"],
            "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "datacontenttype": "application/json",
            "correlationid": corr if _valid_str(corr) else deterministic_id("correlation", src, eid),
            "traceparent": continue_traceparent(origin.get("traceparent"), hex_gen),
            "sourcetopic": source_topic,
            "sourceid": eid,
            "data": data,
        }
        derived.update(_carried_attributes(origin))
        ensure_publishable(target["name"], derived)
        results.append((target, topic, derived))
    return results


def _carried_attributes(origin: dict[str, Any]) -> dict[str, Any]:
    """Optional attributes copied to the projection; a value of the wrong type is left behind."""
    carried: dict[str, Any] = {}
    if _valid_str(origin.get("subject")):
        carried["subject"] = origin["subject"]
    if isinstance(origin.get("dedupverified"), bool):
        carried["dedupverified"] = origin["dedupverified"]
    return carried


def ensure_publishable(target_name: str, derived: dict[str, Any]) -> None:
    """Rejects a derived event that cannot be serialized or exceeds the transport size limit."""
    try:
        size = len(json.dumps(derived, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProjectionError(f"target {target_name} is not serializable {type(exc).__name__}") from exc
    if size > MAX_EVENT_BYTES:
        raise ProjectionError(f"target {target_name} has {size} bytes, limit is {MAX_EVENT_BYTES}")


def _resolve_target_topic(target: dict[str, Any], origin: dict[str, Any]) -> str:
    template = target.get("topic_template")
    if not template:
        return target["topic"]

    def _sub(match: re.Match[str]) -> str:
        path = match.group(1).strip()
        val = extract_path(path, origin)
        if val is MISSING or not isinstance(val, str) or not val:
            raise ProjectionError(f"topic_template path {path} missing or invalid")
        return val

    resolved = TEMPLATE_VAR_RE.sub(_sub, template)
    allowed = target.get("allowed_topics", [])
    if allowed and resolved not in allowed:
        raise ProjectionError(f"resolved topic {resolved} not in allowed_topics")
    return resolved


def _is_finite_number(value: Any) -> bool:
    """A comparison operand must be a real number: no boolean, NaN or infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or math.isfinite(value)
