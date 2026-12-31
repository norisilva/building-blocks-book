"""Declarative field mapper with chainable transform strategies."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Callable

from ingestion.domain.errors import MappingError

PATH_PATTERN = re.compile(r"^[$@](\.[A-Za-z0-9_-]+)+$")
FIELD_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
MAX_MAPPING_DEPTH = 16
MISSING = object()


def _transform_trim(val: Any) -> Any:
    return val.strip() if isinstance(val, str) else val


def _transform_lower(val: Any) -> Any:
    return val.lower() if isinstance(val, str) else val


def _transform_upper(val: Any) -> Any:
    return val.upper() if isinstance(val, str) else val


def _transform_to_int(val: Any) -> Any:
    if isinstance(val, bool):
        raise MappingError("cannot convert bool to int")
    try:
        return int(val)
    except (TypeError, ValueError) as exc:
        raise MappingError("failed to convert value to int") from exc


def _transform_to_float(val: Any) -> Any:
    if isinstance(val, bool):
        raise MappingError("cannot convert bool to float")
    try:
        return float(val)
    except (TypeError, ValueError) as exc:
        raise MappingError("failed to convert value to float") from exc


def _transform_to_string(val: Any) -> Any:
    return "" if val is None else str(val)


def _transform_hash_sha256(val: Any) -> Any:
    if val is None:
        return None
    return hashlib.sha256(str(val).encode("utf-8")).hexdigest()


def _transform_mask(val: Any) -> Any:
    if not isinstance(val, str) or len(val) <= 4:
        return "****" if isinstance(val, str) else val
    return "*" * (len(val) - 4) + val[-4:]


TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "trim": _transform_trim,
    "lower": _transform_lower,
    "upper": _transform_upper,
    "to_int": _transform_to_int,
    "to_float": _transform_to_float,
    "to_string": _transform_to_string,
    "hash_sha256": _transform_hash_sha256,
    "mask": _transform_mask,
}


def is_valid_path(value: Any) -> bool:
    return isinstance(value, str) and PATH_PATTERN.fullmatch(value) is not None


def extract_path(path: str, event: dict[str, Any]) -> Any:
    root, *keys = path.split(".")
    current: Any = event.get("data", MISSING) if root == "$" else event
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return MISSING
        current = current[key]
    return current


def apply_transforms(value: Any, transforms: list[str]) -> Any:
    current = value
    for name in transforms:
        fn = TRANSFORMS.get(name)
        if fn is None:
            raise MappingError(f"unknown transform {name}")
        current = fn(current)
    return current


def apply_mapping(mapping: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    return {field: _resolve_spec(spec, event) for field, spec in mapping.items()}


def _resolve_spec(spec: Any, event: dict[str, Any]) -> Any:
    if isinstance(spec, str):
        val = extract_path(spec, event)
        if val is MISSING:
            raise MappingError(f"missing required source path {spec}")
        return val
    if "$const" in spec:
        return spec["$const"]
    if "$coalesce" in spec:
        for path in spec["$coalesce"]:
            val = extract_path(path, event)
            if val is not MISSING and val is not None:
                return apply_transforms(val, spec.get("$transforms", []))
        if "$default" in spec:
            return spec["$default"]
        raise MappingError("coalesce paths all missing")
    if "$concat" in spec:
        sep = spec.get("$separator", "")
        parts: list[str] = []
        for item in spec["$concat"]:
            if isinstance(item, str) and is_valid_path(item):
                val = extract_path(item, event)
                if val is MISSING:
                    raise MappingError(f"missing concat source path {item}")
                parts.append(str(val))
            else:
                parts.append(str(item))
        return apply_transforms(sep.join(parts), spec.get("$transforms", []))
    if "$path" in spec:
        val = extract_path(spec["$path"], event)
        if val is MISSING:
            if "$default" in spec:
                return spec["$default"]
            raise MappingError(f"missing required source path {spec['$path']}")
        return apply_transforms(val, spec.get("$transforms", []))
    return apply_mapping(spec, event)


def mapped_value_for_path(mapping: dict[str, Any], mapped: dict[str, Any], path: str) -> Any:
    """Value of the first mapping field (document order, depth first) that reads ``path``; MISSING if none does."""
    for field, spec in mapping.items():
        if spec == path or (isinstance(spec, dict) and spec.get("$path") == path):
            return mapped[field]
        if isinstance(spec, dict) and not any(key.startswith("$") for key in spec):
            found = mapped_value_for_path(spec, mapped[field], path)
            if found is not MISSING:
                return found
    return MISSING


def validate_mapping_schema(mapping: Any, field_prefix: str = "mapping", depth_left: int = MAX_MAPPING_DEPTH) -> str | None:
    """Return the location of the first invalid field, or None when the mapping is valid."""
    if depth_left == 0 or not isinstance(mapping, dict) or not mapping:
        return field_prefix
    for name, spec in mapping.items():
        if not isinstance(name, str) or not FIELD_PATTERN.fullmatch(name):
            return f"{field_prefix}.{name}"
        if not _is_leaf_valid(spec):
            if isinstance(spec, dict) and not any(k.startswith("$") for k in spec):
                nested = validate_mapping_schema(spec, f"{field_prefix}.{name}", depth_left - 1)
                if nested:
                    return nested
            else:
                return f"{field_prefix}.{name}"
    return None


def _is_leaf_valid(spec: Any) -> bool:
    if isinstance(spec, str):
        return is_valid_path(spec)
    if not isinstance(spec, dict):
        return False
    keys = set(spec)
    if keys == {"$const"}:
        return True
    if "$path" in keys:
        if not keys <= {"$path", "$default", "$transforms"}:
            return False
        if not is_valid_path(spec["$path"]):
            return False
        return _valid_transforms(spec.get("$transforms", []))
    if "$coalesce" in keys:
        if not keys <= {"$coalesce", "$default", "$transforms"}:
            return False
        paths = spec["$coalesce"]
        if not isinstance(paths, list) or not paths or not all(is_valid_path(p) for p in paths):
            return False
        return _valid_transforms(spec.get("$transforms", []))
    if "$concat" in keys:
        if not keys <= {"$concat", "$separator", "$transforms"}:
            return False
        items = spec["$concat"]
        if not isinstance(items, list) or not items or not isinstance(spec.get("$separator", ""), str):
            return False
        return _valid_transforms(spec.get("$transforms", []))
    return False


def _valid_transforms(transforms: Any) -> bool:
    return isinstance(transforms, list) and all(isinstance(t, str) and t in TRANSFORMS for t in transforms)
