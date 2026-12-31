"""JSON Schema check limited to the keywords of contracts/block.schema.json.

Kept inside the block on purpose: blocks share no code. A test fails when the
schema starts using a keyword that is not enforced here.
"""

from __future__ import annotations

import re
from typing import Any

_TYPES = {
    "null": type(None),
    "boolean": bool,
    "string": str,
    "array": list,
    "object": dict,
}


def schema_violations(instance: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Return one sentence per rule of schema that instance breaks, each naming the path of the value."""
    found: list[str] = []
    for keyword, check in _CHECKS.items():
        if keyword in schema:
            found.extend(check(instance, schema[keyword], schema, path))
    return found


def _same(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


def _check_type(instance: Any, declared: Any, _schema: dict[str, Any], path: str) -> list[str]:
    names = declared if isinstance(declared, list) else [declared]
    if any(type(instance) is _TYPES[name] for name in names):
        return []
    return [f"{path} must be of type {' or '.join(names)}"]


def _check_const(instance: Any, expected: Any, _schema: dict[str, Any], path: str) -> list[str]:
    return [] if _same(instance, expected) else [f"{path} must be {expected!r}"]


def _check_enum(instance: Any, options: list[Any], _schema: dict[str, Any], path: str) -> list[str]:
    if any(_same(instance, option) for option in options):
        return []
    return [f"{path} must be one of {', '.join(map(str, options))}"]


def _check_required(instance: Any, names: list[str], _schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, dict):
        return []
    return [f"{path}.{name} is required" for name in names if name not in instance]


def _check_properties(instance: Any, properties: dict[str, Any], _schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, dict):
        return []
    found: list[str] = []
    for name, subschema in properties.items():
        if name in instance:
            found.extend(schema_violations(instance[name], subschema, f"{path}.{name}"))
    return found


def _check_additional_properties(instance: Any, allowed: bool, schema: dict[str, Any], path: str) -> list[str]:
    if allowed or not isinstance(instance, dict):
        return []
    return [f"{path}.{name} is not a known field" for name in instance if name not in schema.get("properties", {})]


def _check_items(instance: Any, item_schema: dict[str, Any], _schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, list):
        return []
    found: list[str] = []
    for index, item in enumerate(instance):
        found.extend(schema_violations(item, item_schema, f"{path}[{index}]"))
    return found


def _check_min_items(instance: Any, minimum: int, _schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, list) and len(instance) < minimum:
        return [f"{path} must have at least {minimum} item(s)"]
    return []


def _check_min_length(instance: Any, minimum: int, _schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, str) and len(instance) < minimum:
        return [f"{path} must have at least {minimum} character(s)"]
    return []


def _check_pattern(instance: Any, pattern: str, _schema: dict[str, Any], path: str) -> list[str]:
    # In JSON Schema "$" matches only at the very end of the text; in Python it also matches before a final newline.
    anchored = pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern
    if isinstance(instance, str) and re.search(anchored, instance) is None:
        return [f"{path} must match {pattern}"]
    return []


def _check_one_of(instance: Any, options: list[dict[str, Any]], _schema: dict[str, Any], path: str) -> list[str]:
    failures = [schema_violations(instance, option, path) for option in options]
    if sum(1 for failure in failures if not failure) == 1:
        return []
    return [f"{path} must match exactly one of {len(options)} alternatives"]


_CHECKS = {
    "type": _check_type,
    "const": _check_const,
    "enum": _check_enum,
    "required": _check_required,
    "properties": _check_properties,
    "additionalProperties": _check_additional_properties,
    "items": _check_items,
    "minItems": _check_min_items,
    "minLength": _check_min_length,
    "pattern": _check_pattern,
    "oneOf": _check_one_of,
}
SUPPORTED_KEYWORDS = frozenset(_CHECKS)
