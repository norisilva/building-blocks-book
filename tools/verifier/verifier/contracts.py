"""Structural meta-checks of contract documents by declared type: JSON Schema, OpenAPI 3.1 and AsyncAPI 3.

Each check returns human-readable problems and never raises on a malformed document.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterator

JSON_SCHEMA_TYPES = {"null", "boolean", "object", "array", "number", "string", "integer"}
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
PATH_TEMPLATE_RE = re.compile(r"\{([^{}]+)\}")
_SUBSCHEMA_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
_SUBSCHEMA_LISTS = ("allOf", "anyOf", "oneOf", "prefixItems")
_SUBSCHEMAS = ("items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames")
_MISSING = object()


def check_contract(kind: Any, document: Any) -> list[str]:
    """Problems of ``document`` for the contract type ``kind``; types without a meta-check only need to be JSON."""
    check = _CHECKS.get(kind) if isinstance(kind, str) else None
    if check is None:
        return []
    if not isinstance(document, dict):
        return ["must be a JSON object"]
    return check(document)


def check_json_schema(document: dict[str, Any]) -> list[str]:
    return list(_type_keyword_problems(document, "$"))


def _type_keyword_problems(schema: Any, at: str) -> Iterator[str]:
    if not isinstance(schema, dict):
        return
    if "type" in schema and not _valid_type_keyword(schema["type"]):
        yield f"{at}.type is not a valid JSON Schema type: {schema['type']!r}"
    for where, subschema in _subschemas(schema, at):
        yield from _type_keyword_problems(subschema, where)


def _valid_type_keyword(value: Any) -> bool:
    names = value if isinstance(value, list) else [value]
    return bool(names) and all(isinstance(name, str) and name in JSON_SCHEMA_TYPES for name in names)


def _subschemas(schema: dict[str, Any], at: str) -> Iterator[tuple[str, Any]]:
    for keyword in _SUBSCHEMA_MAPS:
        for name, subschema in _as_dict(schema.get(keyword)).items():
            yield f"{at}.{keyword}.{name}", subschema
    for keyword in _SUBSCHEMA_LISTS:
        for index, subschema in enumerate(_as_list(schema.get(keyword))):
            yield f"{at}.{keyword}[{index}]", subschema
    for keyword in _SUBSCHEMAS:
        if keyword in schema:
            yield f"{at}.{keyword}", schema[keyword]


def check_openapi(document: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    version = document.get("openapi")
    if not isinstance(version, str) or not version.startswith("3.1."):
        problems.append(f"openapi must be a 3.1.x version, found {version!r}")
    if not isinstance(document.get("info"), dict):
        problems.append("info must be an object")
    paths = document.get("paths")
    if not isinstance(paths, dict):
        problems.append("paths must be an object")
    for path, item in _as_dict(paths).items():
        problems.extend(_path_item_problems(document, str(path), item))
    if isinstance(paths, dict) and not any(_has_operation(document, item) for item in paths.values()):
        problems.append("paths must declare at least one operation with responses")
    return problems + _unresolved_references(document)


def _has_operation(document: dict[str, Any], item: Any) -> bool:
    item = _as_dict(_dereference(document, item))
    return any(_as_dict(_as_dict(item.get(method)).get("responses")) for method in HTTP_METHODS)


def _path_item_problems(document: dict[str, Any], path: str, item: Any) -> list[str]:
    item = _dereference(document, item)
    if not isinstance(item, dict):
        return [f"path {path} must be an object"]
    problems: list[str] = []
    shared = _path_parameter_names(document, item.get("parameters"))
    templated = PATH_TEMPLATE_RE.findall(path)
    for method in HTTP_METHODS:
        if method not in item:
            continue
        operation = _as_dict(item[method])
        if not _as_dict(operation.get("responses")):
            problems.append(f"{method} {path} has no responses")
        declared = shared | _path_parameter_names(document, operation.get("parameters"))
        for name in templated:
            if name not in declared:
                problems.append(f"{method} {path} does not declare path parameter {name!r}")
    return problems


def _path_parameter_names(document: dict[str, Any], parameters: Any) -> set[str]:
    resolved = (_as_dict(_dereference(document, parameter)) for parameter in _as_list(parameters))
    return {str(parameter.get("name")) for parameter in resolved if parameter.get("in") == "path"}


def check_asyncapi(document: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    version = document.get("asyncapi")
    if not isinstance(version, str) or not version.startswith("3."):
        problems.append(f"asyncapi must be a 3.x version, found {version!r}")
    for section in ("channels", "operations"):
        if not _as_dict(document.get(section)):
            problems.append(f"{section} must be a non-empty object")
    for channel_name, channel in _as_dict(document.get("channels")).items():
        problems.extend(_channel_problems(document, str(channel_name), channel))
    for message_name, message in _as_dict(_as_dict(document.get("components")).get("messages")).items():
        if "payload" not in _as_dict(_dereference(document, message)):
            problems.append(f"component message {message_name!r} has no payload")
    return _unique(problems) + _unresolved_references(document)


def _channel_problems(document: dict[str, Any], channel_name: str, channel: Any) -> list[str]:
    messages = _as_dict(_as_dict(_dereference(document, channel)).get("messages"))
    if not messages:
        return [f"channel {channel_name!r} declares no messages"]
    return [
        f"message {message_name!r} of channel {channel_name!r} has no payload"
        for message_name, message in messages.items()
        if "payload" not in _as_dict(_dereference(document, message))
    ]


def _unresolved_references(document: dict[str, Any]) -> list[str]:
    references = (ref for ref in _references(document) if ref.startswith("#"))
    return _unique(f"unresolved reference {ref!r}" for ref in references if _resolve(document, ref) is _MISSING)


def _references(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            yield node["$ref"]
        for value in node.values():
            yield from _references(value)
    elif isinstance(node, list):
        for value in node:
            yield from _references(value)


def _dereference(document: dict[str, Any], node: Any) -> Any:
    """Follow one local ``$ref``; an unresolved one yields None (reported separately)."""
    if not isinstance(node, dict) or not isinstance(node.get("$ref"), str):
        return node
    target = _resolve(document, node["$ref"]) if node["$ref"].startswith("#") else None
    return None if target is _MISSING else target


def _resolve(document: Any, reference: str) -> Any:
    node = document
    for token in reference[1:].split("/")[1:] if reference != "#" else []:
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and key in node:
            node = node[key]
        elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        else:
            return _MISSING
    return node


def _unique(items: Any) -> list[str]:
    return list(dict.fromkeys(items))


def _as_dict(value: Any) -> dict[Any, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


_CHECKS: dict[str, Callable[[dict[str, Any]], list[str]]] = {
    "json-schema": check_json_schema,
    "openapi": check_openapi,
    "asyncapi": check_asyncapi,
}
