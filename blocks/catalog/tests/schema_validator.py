"""Small standard-library JSON Schema validator covering the keywords used by this block.

Kept inside the tests of each block on purpose: blocks share no code.
"""

from __future__ import annotations

import math
import re
from typing import Any


def is_valid(instance: Any, schema: dict[str, Any]) -> bool:
    return not violations(instance, schema)


def violations(instance: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    found: list[str] = []
    for keyword, check in _CHECKS.items():
        if keyword in schema:
            found.extend(check(instance, schema, path))
    return found


def _matches_type(instance: Any, type_name: str) -> bool:
    if type_name == "null":
        return instance is None
    if type_name == "boolean":
        return isinstance(instance, bool)
    if type_name == "string":
        return isinstance(instance, str)
    if type_name == "array":
        return isinstance(instance, list)
    if type_name == "object":
        return isinstance(instance, dict)
    if isinstance(instance, bool) or not isinstance(instance, (int, float)):
        return False
    if isinstance(instance, float) and not math.isfinite(instance):
        return False
    if type_name == "integer":
        return isinstance(instance, int) or instance.is_integer()
    return type_name == "number"


def _is_number(instance: Any) -> bool:
    return _matches_type(instance, "number")


def _check_type(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    declared = schema["type"]
    names = declared if isinstance(declared, list) else [declared]
    if any(_matches_type(instance, name) for name in names):
        return []
    return [f"{path} is not of type {declared}"]


def _check_enum(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    same = any(type(option) is type(instance) and option == instance for option in schema["enum"])
    return [] if same else [f"{path} is not one of {schema['enum']}"]


def _check_const(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    same = type(schema["const"]) is type(instance) and schema["const"] == instance
    return [] if same else [f"{path} is not {schema['const']!r}"]


def _check_required(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, dict):
        return []
    return [f"{path} misses {name}" for name in schema["required"] if name not in instance]


def _check_properties(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, dict):
        return []
    found: list[str] = []
    for name, subschema in schema["properties"].items():
        if name in instance:
            found.extend(violations(instance[name], subschema, f"{path}.{name}"))
    return found


def _check_additional_properties(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, dict):
        return []
    rule = schema["additionalProperties"]
    extras = [name for name in instance if name not in schema.get("properties", {})]
    if rule is False:
        return [f"{path} has unknown property {name}" for name in extras]
    if rule is True:
        return []
    found: list[str] = []
    for name in extras:
        found.extend(violations(instance[name], rule, f"{path}.{name}"))
    return found


def _check_min_properties(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, dict) and len(instance) < schema["minProperties"]:
        return [f"{path} has too few properties"]
    return []


def _check_items(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if not isinstance(instance, list):
        return []
    found: list[str] = []
    for index, item in enumerate(instance):
        found.extend(violations(item, schema["items"], f"{path}[{index}]"))
    return found


def _check_min_items(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, list) and len(instance) < schema["minItems"]:
        return [f"{path} has too few items"]
    return []


def _check_unique_items(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if not schema["uniqueItems"] or not isinstance(instance, list):
        return []
    seen: list[Any] = []
    for item in instance:
        if item in seen:
            return [f"{path} has duplicate items"]
        seen.append(item)
    return []


def _check_min_length(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, str) and len(instance) < schema["minLength"]:
        return [f"{path} is too short"]
    return []


def _check_max_length(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, str) and len(instance) > schema["maxLength"]:
        return [f"{path} is too long"]
    return []


def _check_pattern(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if isinstance(instance, str) and re.search(schema["pattern"], instance) is None:
        return [f"{path} does not match {schema['pattern']}"]
    return []


def _check_minimum(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if _is_number(instance) and instance < schema["minimum"]:
        return [f"{path} is below {schema['minimum']}"]
    return []


def _check_maximum(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if _is_number(instance) and instance > schema["maximum"]:
        return [f"{path} is above {schema['maximum']}"]
    return []


def _check_exclusive_minimum(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    if _is_number(instance) and instance <= schema["exclusiveMinimum"]:
        return [f"{path} is not above {schema['exclusiveMinimum']}"]
    return []


def _check_one_of(instance: Any, schema: dict[str, Any], path: str) -> list[str]:
    matching = sum(1 for option in schema["oneOf"] if not violations(instance, option, path))
    return [] if matching == 1 else [f"{path} matches {matching} alternatives instead of one"]


_CHECKS = {
    "type": _check_type,
    "enum": _check_enum,
    "const": _check_const,
    "required": _check_required,
    "properties": _check_properties,
    "additionalProperties": _check_additional_properties,
    "minProperties": _check_min_properties,
    "items": _check_items,
    "minItems": _check_min_items,
    "uniqueItems": _check_unique_items,
    "minLength": _check_min_length,
    "maxLength": _check_max_length,
    "pattern": _check_pattern,
    "minimum": _check_minimum,
    "maximum": _check_maximum,
    "exclusiveMinimum": _check_exclusive_minimum,
    "oneOf": _check_one_of,
}
