"""Small JSON Schema validator (standard library only) covering the keywords the repository schemas use.

Supported: type, const, enum, pattern, minLength, maxLength, minimum, maximum, exclusiveMinimum, exclusiveMaximum,
required, properties, additionalProperties, minProperties, items, minItems, maxItems, allOf, anyOf, oneOf, not and
local ``$ref``. Annotations (title, description, default, format) are ignored. A malformed schema is reported as an
error, never raised: that includes a ``$ref`` cycle, a schema whose references fan out beyond MAX_CHECKS checks and a
schema or document nested deeper than the interpreter can follow, a number too large for float arithmetic and a
``pattern`` that the static check refuses (see ``_pattern_is_bounded``), which is not run. That check is a first
line of defence, not a proof: a slow pattern can pass it, and the command line bounds the run with a time limit.
"""

from __future__ import annotations

import re
import warnings
from typing import Any, Callable

MAX_DEPTH = 64
MAX_CHECKS = 200_000
MAX_PATTERN_LENGTH = 256
MAX_MATCHED_LENGTH = 4096
MAX_NESTED_REPEATS = 16
_REPEATS = {"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"}
_BACKREFERENCES = {"GROUPREF", "GROUPREF_EXISTS", "GROUPREF_IGNORE", "GROUPREF_LOC_IGNORE", "GROUPREF_UNI_IGNORE"}

_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "null": lambda v: v is None,
    "boolean": lambda v: isinstance(v, bool),
    "string": lambda v: isinstance(v, str),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "number": lambda v: _is_number(v),
    "integer": lambda v: _is_number(v) and (isinstance(v, int) or v.is_integer()),
}


def validate(instance: Any, schema: Any) -> list[str]:
    """Return one ``<location>: <problem>`` message per violation; an empty list means the instance is valid."""
    try:
        return _Validation(schema).check(instance, schema, "$", 0)
    except _Unverifiable as stop:
        return [str(stop)]
    except RecursionError:
        return ["$: schema or document is nested too deeply to validate"]
    except ArithmeticError as error:
        return [f"$: a number of the schema or document cannot be compared ({type(error).__name__})"]


class _Unverifiable(Exception):
    """The schema cannot be evaluated in bounded work; the message is the single error reported."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_equal(left[k], right[k]) for k in left)
    return type(left) in (int, float) and type(right) in (int, float) and left == right or (type(left) is type(right) and left == right)


class _Validation:
    def __init__(self, root: Any) -> None:
        self._root = root
        self._checks = 0
        self._expanding: set[tuple[str, str]] = set()

    def check(self, value: Any, schema: Any, at: str, depth: int) -> list[str]:
        self._checks += 1
        if self._checks > MAX_CHECKS:
            raise _Unverifiable(f"{at}: schema needs too much work to validate (more than {MAX_CHECKS} checks)")
        if schema is True:
            return []
        if schema is False:
            return [f"{at}: no value is allowed here"]
        if not isinstance(schema, dict):
            return [f"{at}: schema must be an object or a boolean"]
        if depth > MAX_DEPTH:
            return [f"{at}: schema nesting exceeds {MAX_DEPTH} levels"]
        errors: list[str] = []
        for keyword in (self._ref, self._type, self._const_enum, self._string, self._number, self._object, self._array, self._combinators):
            errors.extend(keyword(value, schema, at, depth + 1))
        return errors

    def _ref(self, value: Any, schema: dict[str, Any], at: str, depth: int) -> list[str]:
        if "$ref" not in schema:
            return []
        ref = schema["$ref"]
        target = self._resolve(ref)
        if target is None:
            return [f"{at}: unresolvable $ref {ref!r}"]
        expansion = (ref, at)
        if expansion in self._expanding:
            raise _Unverifiable(f"{at}: cyclic $ref {ref!r}")
        self._expanding.add(expansion)
        try:
            return self.check(value, target, at, depth)
        finally:
            self._expanding.discard(expansion)

    def _resolve(self, ref: Any) -> Any:
        if not isinstance(ref, str) or not ref.startswith("#"):
            return None
        node = self._root
        for token in filter(None, ref[1:].split("/")):
            key = token.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or key not in node:
                return None
            node = node[key]
        return node

    def _type(self, value: Any, schema: dict[str, Any], at: str, _depth: int) -> list[str]:
        if "type" not in schema:
            return []
        declared = schema["type"]
        names = declared if isinstance(declared, list) else [declared]
        if not names or not all(isinstance(n, str) and n in _TYPE_CHECKS for n in names):
            return [f"{at}: schema has an invalid type keyword {declared!r}"]
        if any(_TYPE_CHECKS[n](value) for n in names):
            return []
        return [f"{at}: expected type {' or '.join(names)}"]

    def _const_enum(self, value: Any, schema: dict[str, Any], at: str, _depth: int) -> list[str]:
        errors: list[str] = []
        if "const" in schema and not _equal(value, schema["const"]):
            errors.append(f"{at}: must be {schema['const']!r}")
        if "enum" in schema:
            options = schema["enum"]
            if not isinstance(options, list):
                errors.append(f"{at}: schema enum must be a list")
            elif not any(_equal(value, option) for option in options):
                errors.append(f"{at}: must be one of {options!r}")
        return errors

    def _string(self, value: Any, schema: dict[str, Any], at: str, _depth: int) -> list[str]:
        if "pattern" in schema:
            source = schema["pattern"]
            if not isinstance(source, str):
                return [f"{at}: schema has an invalid pattern {source!r}"]
            if not _pattern_is_bounded(source):
                return [f"{at}: schema has a pattern too complex to verify {source[:MAX_PATTERN_LENGTH]!r}"]
            try:
                pattern = re.compile(source)
            except (re.error, RecursionError, OverflowError):
                return [f"{at}: schema has an invalid pattern {source!r}"]
        if not isinstance(value, str):
            return []
        errors: list[str] = []
        if "pattern" in schema and len(value) > MAX_MATCHED_LENGTH:
            errors.append(f"{at}: longer than {MAX_MATCHED_LENGTH} characters, so it is not matched against the pattern")
        elif "pattern" in schema and not pattern.search(value):
            errors.append(f"{at}: does not match pattern {schema['pattern']!r}")
        if _is_number(schema.get("minLength")) and len(value) < schema["minLength"]:
            errors.append(f"{at}: shorter than {schema['minLength']} characters")
        if _is_number(schema.get("maxLength")) and len(value) > schema["maxLength"]:
            errors.append(f"{at}: longer than {schema['maxLength']} characters")
        return errors

    def _number(self, value: Any, schema: dict[str, Any], at: str, _depth: int) -> list[str]:
        if not _is_number(value):
            return []
        bounds = (
            ("minimum", lambda limit: value < limit, "less than"),
            ("maximum", lambda limit: value > limit, "greater than"),
            ("exclusiveMinimum", lambda limit: value <= limit, "not greater than"),
            ("exclusiveMaximum", lambda limit: value >= limit, "not less than"),
        )
        return [f"{at}: {label} {schema[key]}" for key, broken, label in bounds if _is_number(schema.get(key)) and broken(schema[key])]

    def _object(self, value: Any, schema: dict[str, Any], at: str, depth: int) -> list[str]:
        required, properties = schema.get("required", []), schema.get("properties", {})
        if not isinstance(required, list) or not isinstance(properties, dict):
            return [f"{at}: schema required must be a list and properties an object"]
        if not all(isinstance(name, str) for name in required):
            return [f"{at}: schema required must be a list of strings"]
        if not isinstance(value, dict):
            return []
        errors = [f"{at}: missing required property {name!r}" for name in required if name not in value]
        if _is_number(schema.get("minProperties")) and len(value) < schema["minProperties"]:
            errors.append(f"{at}: fewer than {schema['minProperties']} properties")
        additional = schema.get("additionalProperties", True)
        for name, item in value.items():
            child = f"{at}.{name}"
            if name in properties:
                errors.extend(self.check(item, properties[name], child, depth))
            elif additional is False:
                errors.append(f"{child}: unknown property")
            else:
                errors.extend(self.check(item, additional, child, depth))
        return errors

    def _array(self, value: Any, schema: dict[str, Any], at: str, depth: int) -> list[str]:
        items = schema.get("items", True)
        if not isinstance(items, (dict, bool)):
            return [f"{at}: schema items must be a schema"]
        if not isinstance(value, list):
            return []
        errors: list[str] = []
        if _is_number(schema.get("minItems")) and len(value) < schema["minItems"]:
            errors.append(f"{at}: fewer than {schema['minItems']} items")
        if _is_number(schema.get("maxItems")) and len(value) > schema["maxItems"]:
            errors.append(f"{at}: more than {schema['maxItems']} items")
        for index, item in enumerate(value):
            errors.extend(self.check(item, items, f"{at}[{index}]", depth))
        return errors

    def _combinators(self, value: Any, schema: dict[str, Any], at: str, depth: int) -> list[str]:
        errors: list[str] = []
        for keyword in ("allOf", "anyOf", "oneOf"):
            if keyword not in schema:
                continue
            branches = schema[keyword]
            if not isinstance(branches, list) or not branches:
                errors.append(f"{at}: schema {keyword} must be a non-empty list")
                continue
            results = [self.check(value, branch, at, depth) for branch in branches]
            errors.extend(_combine(keyword, results, at))
        if "not" in schema and not self.check(value, schema["not"], at, depth):
            errors.append(f"{at}: matches a schema it must not match")
        return errors


def _combine(keyword: str, results: list[list[str]], at: str) -> list[str]:
    matches = sum(1 for result in results if not result)
    if keyword == "allOf":
        return [message for result in results for message in result]
    if keyword == "anyOf" and matches == 0:
        return [f"{at}: matches none of the anyOf alternatives"]
    if keyword == "oneOf" and matches != 1:
        return [f"{at}: matches {matches} of the oneOf alternatives, expected exactly 1"]
    return []


def _pattern_is_bounded(source: str) -> bool:
    """False for a pattern that is too long, uses a backreference or repeats a group that itself repeats.

    Small fixed counts are accepted while their product stays within MAX_NESTED_REPEATS, as in ``(\\d{1,3}\\.){3}``.

    The standard library offers no matching timeout, so such a pattern is refused instead of run. One nested form is
    accepted: a repeated group that starts with a literal nothing else in the group can match, as in ``(-[a-z]+)+``.
    """
    if len(source) > MAX_PATTERN_LENGTH:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            parsed = _regex_parser().parse(source)
        return not _unbounded(parsed)
    except re.error:
        return True
    except Exception:
        return False


def _regex_parser() -> Any:
    try:
        from re import _parser
    except ImportError:
        import sre_parse as _parser
    return _parser


def _unbounded(items: Any) -> bool:
    for op, argument in items:
        name = str(op)
        if name in _BACKREFERENCES:
            return True
        if name in _REPEATS and argument[1] * _repeat_weight(argument[2]) > MAX_NESTED_REPEATS and not _delimited(argument[2]):
            return True
        if any(_unbounded(child) for child in _children(name, argument)):
            return True
    return False


def _children(name: str, argument: Any) -> list[Any]:
    """The sub-patterns nested in one parsed item."""
    if name in _REPEATS:
        return [argument[2]]
    if name == "SUBPATTERN":
        return [argument[3]]
    if name == "BRANCH":
        return list(argument[1])
    if name in ("ASSERT", "ASSERT_NOT"):
        return [argument[1]]
    if name == "ATOMIC_GROUP":
        return [argument]
    return []


def _repeat_weight(items: Any) -> int:
    """The largest product of repetition counts nested in ``items``; 0 when nothing in it repeats."""
    weight = 0
    for op, argument in items:
        name = str(op)
        inner = max((_repeat_weight(child) for child in _children(name, argument)), default=0)
        own = argument[1] if name in _REPEATS and argument[1] > 1 else 0
        weight = max(weight, own * max(inner, 1) if own else inner)
    return weight


def _delimited(items: Any) -> bool:
    """The group body starts with a literal that no later item of the body can match, so each repetition is unambiguous."""
    body = list(items)
    while len(body) == 1 and str(body[0][0]) == "SUBPATTERN":
        body = list(body[0][1][3])
    if len(body) < 2 or str(body[0][0]) != "LITERAL":
        return False
    return all(_never_matches(item, body[0][1]) for item in body[1:])


def _never_matches(item: Any, code: int) -> bool:
    name, argument = str(item[0]), item[1]
    if name == "LITERAL":
        return argument != code
    if name == "IN":
        return all(_class_member_excludes(member, code) for member in argument)
    if name in _REPEATS:
        return all(_never_matches(child, code) for child in argument[2])
    if name == "SUBPATTERN":
        return all(_never_matches(child, code) for child in argument[3])
    return False


def _class_member_excludes(member: Any, code: int) -> bool:
    name, argument = str(member[0]), member[1]
    if name == "LITERAL":
        return argument != code
    if name == "RANGE":
        return not argument[0] <= code <= argument[1]
    return False
