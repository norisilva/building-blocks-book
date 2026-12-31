"""Conservative static cost budget for the operator-written key pattern.

Configuration is trusted input. This check does not prove a pattern safe: it
catches the accidental expensive pattern before the process starts.

The pattern is parsed by the standard library parser and judged on the tree;
the pattern text is never analysed, so an escape, a comment or a flag cannot
hide a quantifier. A parser error, a node this module does not list and any
failure of the analysis are a rejection.

Rejected outright: inline comments and the verbose flag, backreferences,
conditional groups, lookahead and lookbehind, a variable repetition
(``*``, ``+``, ``?``, ``{m,n}``, ``{n,}``) of anything other than one
single-character atom, a repetition with a count above 1 of a body that can
match the empty string (an anchor, ``\\b``, an empty group or alternative, a
``{0}`` body, alone or nested), and groups nested deeper than
MAX_GROUP_DEPTH = 8 levels. Capturing, atomic and flag groups count as levels,
and so does the non-capturing group around a repeated body; the parser drops
every other non-capturing group, which costs the matcher nothing. A fixed
repetition ``{n}`` may wrap any other allowed body; groups and alternation are
allowed when not variably repeated.

Cost = starts x choices x length, with N the longest key (key_policy.max_length):

- starts is 1: keys are matched with re.fullmatch, from one start position;
- choices is the product over the tree of min(max, N) - min + 1 for a variable
  repetition and of the number of alternatives for an alternation; a fixed
  repetition raises the choices of its body to the power n;
- length is the number of steps with repetitions expanded: an atom is 1, a
  variable repetition min(max, N), a group its body plus 1 for the entry, a
  fixed repetition of one atom n, a fixed repetition of anything else
  n x (body + 1), a sequence the sum and an alternation its longest alternative.

A pattern is rejected when the cost is above MAX_MATCH_COST = 2_000_000. The
constant comes from measurement on the development machine with keys of 1024
characters. Among about 15_000 accepted patterns built from the shapes of the
fuzz audits (groups at the depth limit under a fixed count, ``{1}`` wrappers, a
quantifier followed by a long fixed repetition, chains of optional atoms), the
slowest, "(?i)^a{0,8}a{0,8}a{0,8}(?:(?:(?:a){1}){1}){906}[^a-z]" (cost
1_999_647), took 0.03 s on Python 3.15 and 0.02 s on Python 3.11, against a
target of 0.5 s. That is the worst case found by directed search and fuzzing,
not a proven maximum.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

# Python 3.11 or newer. The parser is reached only through this attribute and there is no
# fallback: without it every pattern is refused as a configuration error.
_parser: Any = getattr(re, "_parser", None)

MAX_PATTERN_LENGTH = 256
MAX_INPUT_LENGTH = 1024
MAX_MATCH_COST = 2_000_000

_CAP = MAX_MATCH_COST + 1
_COMMENT_OPENER = "(?#"
MAX_GROUP_DEPTH = 8
_ATOMS = {"LITERAL", "NOT_LITERAL", "IN", "ANY", "CATEGORY"}
_GROUPS = {"SUBPATTERN", "ATOMIC_GROUP"}
_REPEATS = {"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"}
_REJECTED = {
    "GROUPREF": "a backreference",
    "GROUPREF_EXISTS": "a conditional group",
    "ASSERT": "a lookahead or lookbehind",
    "ASSERT_NOT": "a lookahead or lookbehind",
}
_REWRITE_HINT = (
    "the key is matched whole, so the pattern is already anchored: bound each quantifier, "
    "for example [a-z]{1,40} instead of [a-z]+, or lower key_policy.max_length"
)


class UnsafePatternError(ValueError):
    """Raised when a pattern is invalid, unsupported or over the cost budget."""


def ensure_safe_pattern(pattern: str, max_input_length: int = MAX_INPUT_LENGTH) -> None:
    """Accept pattern only when its estimated cost on a key of max_input_length characters fits the budget."""
    try:
        cost = _cost(pattern, max_input_length)
    except UnsafePatternError:
        raise
    except re.error as exc:
        raise UnsafePatternError(f"pattern is not a valid regular expression ({exc})") from exc
    except Exception as exc:  # the parser tree is not a public contract: refuse, never crash
        raise UnsafePatternError(f"pattern cannot be analysed ({type(exc).__name__})") from exc
    if cost > MAX_MATCH_COST:
        raise UnsafePatternError(
            f"pattern costs too much to match on a key of {max_input_length} characters "
            f"(estimated cost above {MAX_MATCH_COST}); {_REWRITE_HINT}"
        )


def _cost(pattern: str, longest: int) -> int:
    if _parser is None:
        raise UnsafePatternError(
            "pattern cannot be checked: this Python does not expose the standard parser (re._parser)"
        )
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise UnsafePatternError(f"pattern is longer than {MAX_PATTERN_LENGTH} characters")
    if _COMMENT_OPENER in pattern:
        # The parser drops comments from the tree. The opener is refused wherever it appears,
        # also inside a character class, where an escaped "\?" says the same without it.
        raise UnsafePatternError("pattern uses an inline comment; remove it")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        re.compile(pattern)
        tree = _parser.parse(pattern)
    if tree.state.flags & re.VERBOSE:
        raise UnsafePatternError("pattern uses the verbose flag; write it without the flag")
    starts = 1  # re.fullmatch tries one start position
    choices, length, _width = _sequence(tree, longest, 0)
    return min(starts * choices * max(length, 1), _CAP)


def _sequence(items: Any, longest: int, depth: int) -> tuple[int, int, int]:
    """(choices, length, minimum width) of a sequence: choices multiply, lengths and widths add."""
    choices, length, width = 1, 0, 0
    for operator, argument in items:
        item_choices, item_length, item_width = _node(str(operator), argument, longest, depth)
        choices = min(choices * item_choices, _CAP)
        length = min(length + item_length, _CAP)
        width = min(width + item_width, _CAP)
    return choices, length, width


def _node(operator: str, argument: Any, longest: int, depth: int) -> tuple[int, int, int]:
    if operator in _ATOMS:
        return 1, 1, 1
    if operator == "AT":
        return 1, 0, 0
    if operator in _REJECTED:
        raise UnsafePatternError(f"pattern uses {_REJECTED[operator]}; write the pattern without it")
    if operator == "BRANCH":
        return _branch(argument[1], longest, depth)
    if operator in _REPEATS:
        return _repeat(argument[0], argument[1], argument[2], longest, depth)
    if operator == "SUBPATTERN":
        _group_number, add_flags, del_flags, body = argument
        if (add_flags | del_flags) & re.VERBOSE:
            raise UnsafePatternError("pattern uses the verbose flag; write it without the flag")
        return _group(body, longest, depth)
    if operator == "ATOMIC_GROUP":
        return _group(argument, longest, depth)
    raise UnsafePatternError(f"pattern uses an unsupported construct ({operator})")


def _group(body: Any, longest: int, depth: int) -> tuple[int, int, int]:
    """Entering a group is one step on top of its body."""
    choices, length, width = _sequence(body, longest, _deeper(depth))
    return choices, min(length + 1, _CAP), width


def _deeper(depth: int) -> int:
    if depth >= MAX_GROUP_DEPTH:
        raise UnsafePatternError(
            f"pattern nests groups deeper than {MAX_GROUP_DEPTH} levels; write it with fewer nested groups"
        )
    return depth + 1


def _branch(alternatives: Any, longest: int, depth: int) -> tuple[int, int, int]:
    choices, length, width = len(alternatives), 0, _CAP
    for alternative in alternatives:
        inner_choices, inner_length, inner_width = _sequence(alternative, longest, depth)
        choices = min(choices * inner_choices, _CAP)
        length = max(length, inner_length)
        width = min(width, inner_width)
    return choices, length, width


def _repeat(minimum: int, maximum: int, body: Any, longest: int, depth: int) -> tuple[int, int, int]:
    if len(body) == 1 and str(body[0][0]) in _ATOMS:
        return _repeat_atom(minimum, maximum, longest)
    # The parser drops the non-capturing group around a repeated body, so the level is counted
    # here unless the body is one group node, which counts itself.
    is_group = len(body) == 1 and str(body[0][0]) in _GROUPS
    body_choices, body_length, body_width = _sequence(body, longest, depth if is_group else _deeper(depth))
    if maximum > 1 and body_width == 0:
        raise UnsafePatternError(
            "pattern repeats something that can match the empty string; "
            "repeat only what consumes at least one character"
        )
    if minimum != maximum:
        raise UnsafePatternError(
            "pattern repeats more than one character a variable number of times; "
            "repeat a single character or class, or give the group an exact count such as (?:ab){3}"
        )
    # Every iteration of a body that is not a single character is one step on top of the body.
    length = min(minimum * (body_length + 1), _CAP)
    return _capped_power(body_choices, minimum), length, min(minimum * body_width, _CAP)


def _repeat_atom(minimum: int, maximum: int, longest: int) -> tuple[int, int, int]:
    width = min(minimum, _CAP)
    if minimum == maximum:
        return 1, width, width
    most = min(maximum, longest)
    return max(most - minimum, 0) + 1, max(most, width), width


def _capped_power(base: int, exponent: int) -> int:
    if base <= 1 or exponent == 0:
        return 1
    result = 1
    for _ in range(exponent):
        result *= base
        if result >= _CAP:
            return _CAP
    return result
