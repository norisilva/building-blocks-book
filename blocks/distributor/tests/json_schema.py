"""Small JSON Schema validator for the contract tests (standard library only, kept per block on purpose)."""

from __future__ import annotations

import math
import re
from typing import Any

TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "number": lambda v: _is_number(v),
    "integer": lambda v: _is_number(v) and (isinstance(v, int) or v.is_integer()),
}


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or math.isfinite(value)


def _same(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


def _matches(pattern: str, text: str) -> bool:
    if pattern.startswith("^") and pattern.endswith("$"):
        return re.fullmatch(pattern[1:-1], text) is not None
    return re.search(pattern, text) is not None


def is_valid(value: Any, schema: Any, root: dict[str, Any] | None = None) -> bool:
    root = schema if root is None else root
    if schema is True or schema == {}:
        return True
    if schema is False:
        return False
    if "$ref" in schema:
        target: Any = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        if not is_valid(value, target, root):
            return False
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(TYPE_CHECKS[name](value) for name in names):
            return False
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        return False
    if "const" in schema and not _same(value, schema["const"]):
        return False
    if "allOf" in schema and not all(is_valid(value, sub, root) for sub in schema["allOf"]):
        return False
    if "anyOf" in schema and not any(is_valid(value, sub, root) for sub in schema["anyOf"]):
        return False
    if "oneOf" in schema and sum(is_valid(value, sub, root) for sub in schema["oneOf"]) != 1:
        return False
    if "not" in schema and is_valid(value, schema["not"], root):
        return False
    if isinstance(value, str):
        return _valid_string(value, schema)
    if _is_number(value):
        return schema.get("minimum", value) <= value <= schema.get("maximum", value)
    if isinstance(value, list):
        return _valid_array(value, schema, root)
    if isinstance(value, dict):
        return _valid_object(value, schema, root)
    return True


def _valid_string(value: str, schema: dict[str, Any]) -> bool:
    if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
        return False
    return "pattern" not in schema or _matches(schema["pattern"], value)


def _valid_array(value: list[Any], schema: dict[str, Any], root: dict[str, Any]) -> bool:
    if len(value) < schema.get("minItems", 0):
        return False
    if schema.get("uniqueItems") and any(a == b for i, a in enumerate(value) for b in value[i + 1 :]):
        return False
    return "items" not in schema or all(is_valid(item, schema["items"], root) for item in value)


def _valid_object(value: dict[str, Any], schema: dict[str, Any], root: dict[str, Any]) -> bool:
    if not schema.get("minProperties", 0) <= len(value) <= schema.get("maxProperties", len(value)):
        return False
    if any(name not in value for name in schema.get("required", [])):
        return False
    if "propertyNames" in schema and not all(is_valid(name, schema["propertyNames"], root) for name in value):
        return False
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for name, item in value.items():
        if not is_valid(item, properties[name] if name in properties else extra, root):
            return False
    return True
