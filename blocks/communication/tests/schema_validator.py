"""Minimal JSON Schema validator for tests, limited to the keywords used by this block.

Kept inside the block on purpose: blocks share no code.
"""

from __future__ import annotations

import math
import re
from typing import Any


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and (isinstance(value, int) or math.isfinite(value))


_TYPE_CHECKS = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
    "number": _is_number,
    "integer": lambda value: _is_number(value) and (isinstance(value, int) or value.is_integer()),
}


def _matches_type(value: Any, declared: Any) -> bool:
    names = declared if isinstance(declared, list) else [declared]
    return any(_TYPE_CHECKS[name](value) for name in names)


def _search_ecma(pattern: str, value: str) -> bool:
    # ECMA 262 "$" only matches at the very end of input, unlike Python.
    anchored = pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern
    return re.search(anchored, value) is not None


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        node: Any = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        schema = node
    return schema


def _string_errors(value: str, schema: dict[str, Any], path: str) -> list[str]:
    errors = []
    if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", len(value)):
        errors.append(f"{path} has wrong length")
    if "pattern" in schema and not _search_ecma(schema["pattern"], value):
        errors.append(f"{path} violates pattern")
    return errors


def _number_errors(value: float, schema: dict[str, Any], path: str) -> list[str]:
    errors = []
    if "minimum" in schema and value < schema["minimum"]:
        errors.append(f"{path} is below minimum")
    if "maximum" in schema and value > schema["maximum"]:
        errors.append(f"{path} is above maximum")
    return errors


def _object_errors(value: dict[str, Any], schema: dict[str, Any], root: dict[str, Any], path: str) -> list[str]:
    errors = [f"{path}.{name} is required" for name in schema.get("required", []) if name not in value]
    if not schema.get("minProperties", 0) <= len(value) <= schema.get("maxProperties", len(value)):
        errors.append(f"{path} has wrong number of properties")
    properties = schema.get("properties", {})
    additional = schema.get("additionalProperties", True)
    for name, item in value.items():
        if "propertyNames" in schema:
            errors.extend(schema_errors(name, schema["propertyNames"], root, f"{path}.{name} (name)"))
        if name in properties:
            errors.extend(schema_errors(item, properties[name], root, f"{path}.{name}"))
        elif additional is False:
            errors.append(f"{path}.{name} is not allowed")
        elif isinstance(additional, dict):
            errors.extend(schema_errors(item, additional, root, f"{path}.{name}"))
    return errors


def _array_errors(value: list[Any], schema: dict[str, Any], root: dict[str, Any], path: str) -> list[str]:
    errors = []
    if len(value) < schema.get("minItems", 0):
        errors.append(f"{path} has too few items")
    if "items" in schema:
        for index, item in enumerate(value):
            errors.extend(schema_errors(item, schema["items"], root, f"{path}[{index}]"))
    return errors


def schema_errors(value: Any, schema: dict[str, Any], root: dict[str, Any] | None = None, path: str = "$") -> list[str]:
    root = schema if root is None else root
    schema = _resolve(schema, root)
    if "type" in schema and not _matches_type(value, schema["type"]):
        return [f"{path} has wrong type"]
    errors: list[str] = []
    if "enum" in schema and not any(value == item and type(value) is type(item) for item in schema["enum"]):
        errors.append(f"{path} is not in enum")
    if "anyOf" in schema and all(schema_errors(value, option, root, path) for option in schema["anyOf"]):
        errors.append(f"{path} matches no anyOf option")
    if "oneOf" in schema and sum(not schema_errors(value, option, root, path) for option in schema["oneOf"]) != 1:
        errors.append(f"{path} must match exactly one oneOf option")
    if isinstance(value, str):
        errors.extend(_string_errors(value, schema, path))
    if _is_number(value):
        errors.extend(_number_errors(value, schema, path))
    if isinstance(value, dict):
        errors.extend(_object_errors(value, schema, root, path))
    if isinstance(value, list):
        errors.extend(_array_errors(value, schema, root, path))
    return errors
