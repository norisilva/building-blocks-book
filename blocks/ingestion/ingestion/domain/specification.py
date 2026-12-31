"""Composite Specification Pattern for declarative event filtering."""

from __future__ import annotations

import re
from typing import Any

from ingestion.domain.mapper import MISSING, extract_path, is_valid_path
from ingestion.domain.regex_safety import MAX_REGEX_INPUT_LENGTH, regex_rejection

LEAF_OPS = {"eq", "neq", "in", "not_in", "exists", "gt", "gte", "lt", "lte", "regex"}
MAX_SPECIFICATION_DEPTH = 16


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
        return all(matches_specification(child, event) for child in spec["all"])
    if "any" in spec:
        return any(matches_specification(child, event) for child in spec["any"])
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
        return any(json_equals(val, item) for item in spec["in"])
    if "not_in" in spec:
        return not any(json_equals(val, item) for item in spec["not_in"])
    if "regex" in spec:
        fits = isinstance(val, str) and len(val) <= MAX_REGEX_INPUT_LENGTH
        return fits and re.search(spec["regex"], val) is not None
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
    """Return the location of the first invalid node (with the reason, for a regex), or None when the tree is valid."""
    return None if spec is None else _validate_node(spec, prefix, MAX_SPECIFICATION_DEPTH)


def _validate_node(spec: Any, prefix: str, depth_left: int) -> str | None:
    if depth_left == 0 or not isinstance(spec, dict) or not spec:
        return prefix
    for combinator in ("all", "any"):
        if combinator in spec:
            children = spec[combinator]
            if set(spec) != {combinator} or not isinstance(children, list) or not children:
                return prefix
            for i, child in enumerate(children):
                err = _validate_node(child, f"{prefix}.{combinator}[{i}]", depth_left - 1)
                if err:
                    return err
            return None
    if "not" in spec:
        return _validate_node(spec["not"], f"{prefix}.not", depth_left - 1) if set(spec) == {"not"} else prefix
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
    if op in {"gt", "gte", "lt", "lte"} and (isinstance(spec[op], bool) or not isinstance(spec[op], (int, float))):
        return f"{prefix}.{op}"
    if op == "regex":
        rejection = regex_rejection(spec[op])
        return f"{prefix}.{op}: {rejection}" if rejection else None
    return None
