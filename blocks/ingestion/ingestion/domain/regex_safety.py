"""Conservative static cost budget for operator-written regular expressions.

The standard library matcher backtracks and cannot be interrupted, so the
loader accepts a ``when`` pattern only when an estimate of its worst-case cost
fits a budget. The estimate is computed on the tree built by the standard
library parser, the same tree the matcher compiles; the pattern text is never
scanned for quantifiers. The parser is reached with ``getattr(re, "_parser",
None)``; when it is unavailable every pattern is rejected.

Rejected outright: inline comments, the verbose flag, backreferences,
conditional groups, lookahead and lookbehind, a variable repetition
(``*``, ``+``, ``?``, ``{m,n}``, ``{n,}``) of anything other than one
single-character atom, a repetition with a count above 1 whose body can match
the empty string (anchors, ``\\b``, an empty group, an empty alternative, a
``{0}`` body and their combinations), and groups nested deeper than
MAX_GROUP_NESTING = 8 levels (capturing, atomic and flag groups; a plain
``(?:...)`` is dropped by the parser and is not in the tree). A fixed
repetition ``{n}`` may wrap any other allowed body. A parser error, a parser
warning, an unknown node or any failure of this module is a rejection as well.

``cost = starts * choices * length`` with N = MAX_REGEX_INPUT_LENGTH:

- ``starts`` is 1 when the pattern is anchored at the start (first top-level
  element ``^`` or ``\\A``, one top-level alternative, no multiline flag) and
  N otherwise, because the block uses ``re.search``;
- ``choices`` multiplies ``min(max, N) - min + 1`` per variable repetition and
  the number of alternatives per alternation; ``{n}`` raises the choices of
  its body to the power ``n``;
- ``length`` counts steps: 1 per atom, ``min(max, N)`` per variable
  repetition, the body plus 1 per group, ``n`` per ``{n}`` of a single atom
  and ``n * (body + 1)`` per ``{n}`` of anything else, the sum of a sequence
  and the longest alternative of an alternation.

MAX_REGEX_COST = 17_000_000. Measured on the development machine (value of
4096 characters), the slowest accepted pattern took 0.29 s on Python 3.15 and
0.33 s on Python 3.11: ``(?:a|)(?:`` + 28 nested ``(?:a){1}`` wrappers +
``){71}$``. That is the worst case found by directed search and fuzzing, not a
proven maximum: about 45 shapes built from the audited families (nested groups
under a fixed count, ``{1}`` wrappers, a quantifier followed by a long fixed
repetition, optional chains), each sized to the largest count the loader
accepts. The target is 0.5 s; 17_000_000 is the lowest budget that still
accepts one anchored unbounded quantifier such as ``^order-.*$``. This is a
budget against accidental catastrophic patterns in trusted configuration, not
a guarantee for every pattern.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

# The tree the matcher compiles. The standard library has no public parser; without this one every pattern is rejected.
_parser: Any = getattr(re, "_parser", None)

MAX_REGEX_LENGTH = 256
MAX_REGEX_INPUT_LENGTH = 4096
MAX_REGEX_COST = 17_000_000
MAX_GROUP_NESTING = 8
_OVER_BUDGET = MAX_REGEX_COST + 1
_ATOMS = ("LITERAL", "NOT_LITERAL", "IN", "ANY", "CATEGORY")
_REPEATS = ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")
_START_ANCHORS = ("AT_BEGINNING", "AT_BEGINNING_STRING")
_REJECTED_NODES = {
    "GROUPREF": "a backreference",
    "GROUPREF_EXISTS": "a conditional group",
    "ASSERT": "a lookahead or lookbehind",
    "ASSERT_NOT": "a lookahead or lookbehind",
}
_REWRITE = "anchor the pattern with ^ and bound each quantifier, as in ^[a-z]{1,40}-[0-9]{1,12}$"


class UnsupportedPattern(Exception):
    """A construct the cost model refuses; the message is the reason shown to the operator."""


def is_safe_regex(pattern: Any) -> bool:
    """True when the loader accepts the pattern."""
    return regex_rejection(pattern) is None


def regex_rejection(pattern: Any) -> str | None:
    """Reason the pattern is refused, with the rewrite, or None when it fits the budget."""
    reason = _rejection_reason(pattern)
    return None if reason is None else f"{reason}; {_REWRITE}"


def _rejection_reason(pattern: Any) -> str | None:
    if not isinstance(pattern, str):
        return "pattern is not a string"
    if len(pattern) > MAX_REGEX_LENGTH:
        return f"pattern is longer than {MAX_REGEX_LENGTH} characters"
    if _parser is None:
        return "pattern cannot be analysed: the standard library regex parser is unavailable in this Python"
    if "(?#" in pattern:
        # The parser drops comments from the tree. This only refuses: the cost never depends on the text.
        return "pattern has an inline comment (or the literal text '(?#')"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            tree = _parser.parse(pattern)
            re.compile(pattern)
        cost = search_cost(tree)
    except UnsupportedPattern as unsupported:
        return f"pattern uses {unsupported}"
    except Exception:  # whatever the parser or the analysis cannot handle is a refused pattern, not a crash
        return "pattern does not compile cleanly or cannot be analysed"
    if cost > MAX_REGEX_COST:
        return f"estimated matching cost (starts x choices x length) is above {MAX_REGEX_COST}"
    return None


def search_cost(tree: Any) -> int:
    """Estimated cost of one ``re.search`` in the longest evaluated value, capped just above the budget."""
    flags = tree.state.flags
    if flags & re.VERBOSE:
        raise UnsupportedPattern("the verbose flag")
    nodes = list(tree)
    anchored = bool(nodes) and _is(nodes[0][0], ("AT",)) and _is(nodes[0][1], _START_ANCHORS) and not flags & re.MULTILINE
    choices, length = _sequence(nodes, 0)
    starts = 1 if anchored else MAX_REGEX_INPUT_LENGTH
    return _capped(_capped(starts * choices) * max(length, 1))


def _is(code: Any, names: tuple[str, ...]) -> bool:
    """True when the parser code is one of the named constants of the parser in use."""
    return any(code is getattr(_parser, name, None) for name in names)


def _capped(value: int) -> int:
    return min(value, _OVER_BUDGET)


def _sequence(nodes: Any, depth: int) -> tuple[int, int]:
    """(choices, length) of the nodes in sequence: choices multiply and lengths add."""
    choices, length = 1, 0
    for operator, argument in nodes:
        node_choices, node_length = _node(operator, argument, depth)
        choices = _capped(choices * node_choices)
        length = _capped(length + node_length)
    return choices, length


def _node(operator: Any, argument: Any, depth: int) -> tuple[int, int]:
    if _is(operator, _ATOMS):
        return 1, 1
    if _is(operator, ("AT",)):
        return 1, 0
    if _is(operator, _REPEATS):
        return _repeat(*argument, depth)
    if _is(operator, ("SUBPATTERN",)):
        _, added_flags, removed_flags, body = argument
        if (added_flags | removed_flags) & re.VERBOSE:
            raise UnsupportedPattern("the verbose flag")
        return _group(body, depth)
    if _is(operator, ("BRANCH",)):
        return _branch(argument[1], depth)
    if _is(operator, ("ATOMIC_GROUP",)):
        return _group(argument, depth)
    # A node added by a newer parser is refused like the constructs named here.
    raise UnsupportedPattern(_rejected_construct(operator))


def _rejected_construct(operator: Any) -> str:
    for name, construct in _REJECTED_NODES.items():
        if _is(operator, (name,)):
            return construct
    return "a construct outside the cost model"


def _group(body: Any, depth: int) -> tuple[int, int]:
    """A group of any kind is one nesting level and one step each time it is entered."""
    if depth >= MAX_GROUP_NESTING:
        raise UnsupportedPattern(f"groups nested deeper than {MAX_GROUP_NESTING} levels")
    choices, length = _sequence(body, depth + 1)
    return choices, _capped(length + 1)


def _repeat(least: int, most: int, body: Any, depth: int) -> tuple[int, int]:
    if most > 1 and _minimum_width(body) == 0:
        raise UnsupportedPattern("a repetition whose body can match the empty string")
    single_atom = len(body) == 1 and _is(body[0][0], _ATOMS)
    if least == most:
        choices, length = _sequence(body, depth)
        return _fixed_repeat(least, choices, length if single_atom else length + 1)
    if not single_atom:
        raise UnsupportedPattern("a variable quantifier (*, +, ?, {m,n}) over more than a single character")
    longest = min(most, MAX_REGEX_INPUT_LENGTH)
    return max(longest - least + 1, 1), longest


def _fixed_repeat(count: int, choices: int, iteration_length: int) -> tuple[int, int]:
    total = 1
    for _ in range(count if choices > 1 else 0):
        total = _capped(total * choices)
        if total == _OVER_BUDGET:
            break
    return total, _capped(count * iteration_length)


def _branch(alternatives: Any, depth: int) -> tuple[int, int]:
    choices, length = len(alternatives), 0
    for alternative in alternatives:
        alternative_choices, alternative_length = _sequence(alternative, depth)
        choices = _capped(choices * alternative_choices)
        length = max(length, alternative_length)
    return choices, length


def _minimum_width(nodes: Any) -> int:
    """Fewest characters the nodes can consume, capped at 1: 0 means they can match the empty string."""
    return 1 if any(_node_minimum_width(operator, argument) for operator, argument in nodes) else 0


def _node_minimum_width(operator: Any, argument: Any) -> int:
    if _is(operator, _ATOMS):
        return 1
    if _is(operator, _REPEATS):
        return _minimum_width(argument[2]) if argument[0] > 0 else 0
    if _is(operator, ("SUBPATTERN",)):
        return _minimum_width(argument[3])
    if _is(operator, ("BRANCH",)):
        return min(_minimum_width(alternative) for alternative in argument[1])
    if _is(operator, ("ATOMIC_GROUP",)):
        return _minimum_width(argument)
    return 0  # anchors and boundaries; anything else is refused by the cost walk
