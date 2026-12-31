"""Small JSON Schema validator for the config contract tests (stdlib only).

Supports exactly the keywords used by contracts/config.schema.json. It is
duplicated per block on purpose: blocks do not share code.
"""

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


def _json_equal(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


def _search(pattern: str, text: str) -> bool:
    # ECMA "$" never matches before a trailing newline; Python's does.
    anchored = pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern
    return re.search(anchored, text) is not None


def is_valid(instance: Any, schema: dict[str, Any], root: dict[str, Any] | None = None) -> bool:
    root = schema if root is None else root
    if "$ref" in schema:
        return is_valid(instance, _resolve(schema["$ref"], root), root)
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(TYPE_CHECKS[name](instance) for name in names):
            return False
    if "enum" in schema and not any(_json_equal(instance, option) for option in schema["enum"]):
        return False
    if "oneOf" in schema and sum(is_valid(instance, option, root) for option in schema["oneOf"]) != 1:
        return False
    if isinstance(instance, str) and not _valid_string(instance, schema):
        return False
    if _is_number(instance) and not _valid_number(instance, schema):
        return False
    if isinstance(instance, list) and not _valid_array(instance, schema, root):
        return False
    if isinstance(instance, dict) and not _valid_object(instance, schema, root):
        return False
    return True


def _resolve(ref: str, root: dict[str, Any]) -> dict[str, Any]:
    node: Any = root
    for part in ref.removeprefix("#/").split("/"):
        node = node[part]
    return node


def _valid_string(text: str, schema: dict[str, Any]) -> bool:
    if len(text) < schema.get("minLength", 0) or len(text) > schema.get("maxLength", len(text)):
        return False
    return "pattern" not in schema or _search(schema["pattern"], text)


def _valid_number(number: Any, schema: dict[str, Any]) -> bool:
    return schema.get("minimum", number) <= number <= schema.get("maximum", number)


def _valid_array(items: list[Any], schema: dict[str, Any], root: dict[str, Any]) -> bool:
    if len(items) < schema.get("minItems", 0):
        return False
    return "items" not in schema or all(is_valid(item, schema["items"], root) for item in items)


def _valid_object(obj: dict[str, Any], schema: dict[str, Any], root: dict[str, Any]) -> bool:
    if any(name not in obj for name in schema.get("required", [])):
        return False
    if len(obj) < schema.get("minProperties", 0) or len(obj) > schema.get("maxProperties", len(obj)):
        return False
    names = schema.get("propertyNames")
    if names is not None and not all(is_valid(key, names, root) for key in obj):
        return False
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for key, value in obj.items():
        if key in properties:
            if not is_valid(value, properties[key], root):
                return False
        elif extra is False or (isinstance(extra, dict) and not is_valid(value, extra, root)):
            return False
    return True
