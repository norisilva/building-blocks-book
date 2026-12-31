"""Conservative static cost budget for operator-written regular expressions.

The check walks the tree built by the standard library parser; the cost is
never read from the pattern text, so a comment, verbose mode or an escape
cannot hide a quantifier. Configuration is trusted input: the budget stops an
accidental catastrophic pattern, it does not prove a time limit.

Rejected outright: inline comments, verbose mode, backreferences, conditional
groups, lookahead and lookbehind, any construct the analyser does not know,
a variable repetition (`*`, `+`, `?`, `{m,n}`, `{n,}`) of anything other
than one single-character atom, a repetition with a count above 1 of a body
that can match the empty string (anchors, `\\b`, an empty group or alternative,
a `{0}` body), and groups nested more than MAX_GROUP_DEPTH levels deep. A
repeated non-capturing group counts as one level; a non-capturing group that
is not repeated is absent from the parser tree, costs the matcher nothing and
is not counted. A fixed repetition `{n}` may wrap a group.

Cost = starts x choices x length, on a value of MAX_REGEX_INPUT_CHARS (N):
- starts: 1 when the pattern begins with `^` or `\\A` at top level without
  the multiline flag (the block evaluates with `re.search`), otherwise N;
- choices: the product, over the tree, of `min(max, N) - min + 1` for each
  variable repetition and of the number of alternatives for each alternation;
  a fixed repetition raises the choices of its body to the power `n`;
- length: steps with repetitions expanded. One step for each character, one
  for each entry into a capturing or atomic group (group = body + 1) and one
  for each iteration of a repetition whose body is not a single-character
  atom (fixed repetition = n x (body + 1)).

A pattern is rejected when the cost is above MAX_SEARCH_COST = 2_000_000. At
that budget an unbounded quantifier never fits, since one costs 4097 x 4096.
Measured on the development machine, value of 4096 characters, over the 1536
costliest accepted patterns built from the audited shapes (nested groups under
a fixed count, `{1}` wrappers, a quantifier followed by a long fixed
repetition, optional chains): about 0.034 s on Python 3.15.3 and 0.042 s on
Python 3.11.9, see MEASURED_WORST_CASE. This is the worst case found by
directed search and fuzzing, not a proven maximum.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

MAX_PATTERN_LENGTH = 256
MAX_REGEX_INPUT_CHARS = 4096
MAX_GROUP_DEPTH = 8
MAX_SEARCH_COST = 2_000_000
MEASURED_WORST_CASE = "(?:(?:(?:(?:(?:(?:(?:(?:[ab]){1}){1}){1}){1}){1}){1}){1}){60}[^a-z]: about 0.04 s on Python 3.11"
_OVER_BUDGET = MAX_SEARCH_COST + 1
_REWRITE = "anchor the pattern with ^ and bound each quantifier, as in [a-z]{1,64}"
_ATOMS = frozenset({"LITERAL", "NOT_LITERAL", "IN", "ANY", "CATEGORY"})
_REPEATS = frozenset({"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"})
_STARTS = frozenset({"AT_BEGINNING", "AT_BEGINNING_STRING"})
_GROUPS = frozenset({"SUBPATTERN", "ATOMIC_GROUP"})
_VERBOSE = "pattern uses verbose mode: write it without the x flag"
_Cost = tuple[int, int, int]  # choices, length in steps, minimum width in characters
_REFUSED = {
    "GROUPREF": "a backreference",
    "GROUPREF_EXISTS": "a conditional group",
    "ASSERT": "a lookahead or lookbehind",
    "ASSERT_NOT": "a lookahead or lookbehind",
}


# Python 3.11 or newer. The repository verifier forbids importing sre_parse, so there is
# no fallback: without the parser every pattern is refused as a configuration error.
_parser: Any = getattr(re, "_parser", None)


class UnsafePatternError(ValueError):
    """Raised when a pattern is invalid, unsupported or over the cost budget."""


def ensure_safe_pattern(pattern: str) -> None:
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise UnsafePatternError(f"pattern is longer than {MAX_PATTERN_LENGTH} characters")
    if "(?#" in pattern:  # the parser drops comments from the tree; refusing by text only over-rejects
        raise UnsafePatternError("pattern uses an inline comment: remove it")
    try:
        cost = estimated_search_cost(pattern)
    except UnsafePatternError:
        raise
    except re.error as exc:
        raise UnsafePatternError(f"pattern is not a valid regular expression ({exc})") from exc
    except Exception as exc:  # the analyser must never end the process with a traceback
        raise UnsafePatternError(f"pattern cannot be analysed ({type(exc).__name__})") from exc
    if cost > MAX_SEARCH_COST:
        raise UnsafePatternError(f"pattern is over the cost budget: {_REWRITE}")


def estimated_search_cost(pattern: str) -> int:
    """Worst-case estimate (starts x choices x length) of one search over the largest value."""
    if _parser is None:
        raise UnsafePatternError("the regular expression parser of this Python is unavailable: regex cannot be checked")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        re.compile(pattern)
        tree = _parser.parse(pattern)
    flags = tree.state.flags
    if flags & re.VERBOSE:
        raise UnsafePatternError(_VERBOSE)
    items = list(tree)
    starts = 1 if _is_anchored(items, flags) else MAX_REGEX_INPUT_CHARS
    choices, length, _width = _sequence_cost(items, 0)
    return _capped(starts * choices * max(length, 1))


def _is_anchored(items: list[Any], flags: int) -> bool:
    if not items or flags & re.MULTILINE or str(items[0][0]) != "AT":
        return False
    return str(items[0][1]) in _STARTS


def _sequence_cost(items: Any, depth: int) -> _Cost:
    """Choices multiply along a sequence; lengths and minimum widths add up."""
    choices, length, width = 1, 0, 0
    for op, argument in items:
        item_choices, item_length, item_width = _node_cost(str(op), argument, depth)
        choices = _capped(choices * item_choices)
        length += item_length
        width += item_width
    return choices, length, width


def _node_cost(op: str, argument: Any, depth: int) -> _Cost:
    if op in _ATOMS:
        return 1, 1, 1
    if op == "AT":
        return 1, 0, 0
    if op == "BRANCH":
        return _branch_cost(argument[1], depth)
    if op == "SUBPATTERN":
        _group, add_flags, del_flags, body = argument
        if (add_flags | del_flags) & re.VERBOSE:
            raise UnsafePatternError(_VERBOSE)
        return _group_cost(body, depth)
    if op == "ATOMIC_GROUP":
        return _group_cost(argument, depth)
    if op in _REPEATS:
        return _repeat_cost(*argument, depth)
    if op in _REFUSED:
        raise UnsafePatternError(f"pattern uses {_REFUSED[op]}: rewrite it without one")
    raise UnsafePatternError(f"pattern uses an unsupported construct ({op})")


def _group_cost(body: Any, depth: int) -> _Cost:
    """Entering a group is one step on top of its body."""
    choices, length, width = _sequence_cost(body, _deeper(depth))
    return choices, length + 1, width


def _deeper(depth: int) -> int:
    if depth >= MAX_GROUP_DEPTH:
        raise UnsafePatternError(f"pattern nests groups more than {MAX_GROUP_DEPTH} levels deep: flatten it")
    return depth + 1


def _branch_cost(alternatives: Any, depth: int) -> _Cost:
    choices, length, width = len(alternatives), 0, None
    for alternative in alternatives:
        inner_choices, inner_length, inner_width = _sequence_cost(alternative, depth)
        choices = _capped(choices * inner_choices)
        length = max(length, inner_length)
        width = inner_width if width is None else min(width, inner_width)
    return choices, length, width or 0


def _repeat_cost(least: int, most: int, body: Any, depth: int) -> _Cost:
    first = str(body[0][0]) if len(body) == 1 else ""
    if least != most:
        if first not in _ATOMS:
            raise UnsafePatternError(
                "pattern repeats a group a variable number of times: "
                "repeat one character class, or give the group a fixed count such as {3}"
            )
        most = min(most, MAX_REGEX_INPUT_CHARS)
        return most - min(least, most) + 1, most, min(least, most)
    if first in _ATOMS:
        return 1, least, least
    # The parser drops a non-capturing group under a repetition: it still counts as one level.
    inner_depth = depth if first in _GROUPS else _deeper(depth)
    choices, length, width = _sequence_cost(body, inner_depth)
    if least > 1 and width == 0:
        raise UnsafePatternError(
            "pattern repeats something that can match the empty string: "
            "make the repeated part consume at least one character"
        )
    return _power(choices, least), least * (length + 1), least * width


def _power(base: int, exponent: int) -> int:
    result = 1
    if base > 1:
        for _ in range(exponent):
            result *= base
            if result > MAX_SEARCH_COST:
                return _OVER_BUDGET
    return result


def _capped(cost: int) -> int:
    return min(cost, _OVER_BUDGET)
