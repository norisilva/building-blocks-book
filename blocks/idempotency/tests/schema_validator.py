"""Minimal JSON Schema validator for tests, limited to the keywords used by this block.

Kept inside the block on purpose: blocks share no code.
"""

from __future__ import annotations

import re
from typing import Any

_TYPE_CHECKS = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
    "number": lambda value: _is_number(value),
    "integer": lambda value: _is_number(value) and (isinstance(value, int) or value.is_integer()),
}


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or value == value and value not in (float("inf"), float("-inf"))


def _same(value: Any, expected: Any) -> bool:
    return type(value) is type(expected) and value == expected


def _matches_type(value: Any, declared: Any) -> bool:
    names = declared if isinstance(declared, list) else [declared]
    return any(_TYPE_CHECKS[name](value) for name in names)


def _search_ecma(pattern: str, value: str) -> bool:
    # ECMA 262 "$" only matches at the very end of input, unlike Python.
    anchored = pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern
    return re.search(anchored, value) is not None


def schema_errors(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    errors: list[str] = []
    if "type" in schema and not _matches_type(value, schema["type"]):
        return [f"{path} has wrong type"]
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        errors.append(f"{path} is not in enum")
    if "const" in schema and not _same(value, schema["const"]):
        errors.append(f"{path} is not the constant")
    for part in schema.get("allOf", []):
        errors.extend(schema_errors(value, part, path))
    if "if" in schema and not schema_errors(value, schema["if"], path):
        errors.extend(schema_errors(value, schema.get("then", {}), path))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", len(value)):
            errors.append(f"{path} has wrong length")
        if "pattern" in schema and not _search_ecma(schema["pattern"], value):
            errors.append(f"{path} violates pattern")
    if _is_number(value):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path} is below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path} is above maximum")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        errors.extend(f"{path}.{name} is required" for name in schema.get("required", []) if name not in value)
        for name, item in value.items():
            if name in properties:
                errors.extend(schema_errors(item, properties[name], f"{path}.{name}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{name} is not allowed")
    return errors
