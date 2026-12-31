"""Conservative static cost budget for operator-written regular expressions.

Configuration is trusted input. This check stops an accidental catastrophic
pattern at load time; it is not a guarantee against every pattern.

The pattern is parsed by the standard library parser and the cost is computed
on the resulting tree, never on the pattern text. A parser error, a node type
not listed here or any exception in the analyser is a rejection.

Rejected outright: inline comments, the verbose flag, backreferences,
conditional groups, lookahead and lookbehind, a variable repetition
(`*`, `+`, `?`, `{m,n}`, `{n,}`) whose body is anything other than one
single-character atom, any repetition with a count above 1 whose body can
match the empty string (anchors, `\\b`, an empty group, an empty alternative,
a `{0}` body and their combinations), and groups nested deeper than
MAX_GROUP_DEPTH = 8 levels, capturing, non-capturing and atomic alike. The
depth is read from the parser's own tokens, because the parser drops a plain
non-capturing group from the tree. The parser is `re._parser`; when the
interpreter does not have it, every pattern is rejected.

    cost = starts x choices x length, with N = MAX_REGEX_INPUT_CHARS

- starts: 1 when the first top-level element is `^` or `\\A`, the top level has
  a single alternative and the multiline flag is off; otherwise N.
- choices: product over the whole tree of min(max, N) - min + 1 for each
  variable repetition and of the number of alternatives for each alternation;
  a fixed repetition `{n}` raises the choices of its body to the power n.
- length: steps with repetitions expanded. An atom or an anchor is 1, a
  variable repetition is min(max, N), a sequence adds and an alternation takes
  its longest alternative. A group is its body + 1. A fixed repetition of one
  single-character atom is n; of any other body it is n x (body + 1).

A pattern is rejected when cost > REGEX_COST_BUDGET = 2_000_000. With N = 4096
no unbounded quantifier fits (N x N is over the budget), and an unanchored
pattern fits only while choices x length <= 488.

Measurement (Windows, Python 3.15 and 3.11, value of 4096 characters): the
slowest accepted patterns were seven nested `(?:...){1}` wrappers under a fixed
count, `(?:(?:(?:(?:(?:(?:(?:(?:a){1}){1}){1}){1}){1}){1}){1}){60}b` and the
same shape after `(?:a|)` with `{30}$`, at about 0.035 s. This is the worst
case found by directed search and fuzzing, not a proven maximum. The search
here was 36 shapes taken from the fuzz audits (nested groups under a large
fixed count, `{1}` wrappers, a quantifier followed by a long fixed repetition,
optional chains), each sized to the edge of the budget and timed on five
values. Time grew in proportion to the budget: the same shapes took about
0.06 s at 4_000_000 and 0.34 s at 20_000_000, so 2_000_000 leaves a margin of
about fifteen times under the 0.5 s target. Before the group and iteration
steps, 28 nested `{1}` wrappers under `{2400}` took 6.4 s inside a budget of
20_000_000.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

# Standard library parser, read only as an attribute of `re`. Without it, every pattern is rejected.
_regex_parser: Any = getattr(re, "_parser", None)

MAX_REGEX_LENGTH = 256
MAX_REGEX_INPUT_CHARS = 4096
MAX_GROUP_DEPTH = 8
REGEX_COST_BUDGET = 2_000_000
REWRITE_HINT = "anchor the pattern with ^ and bound each quantifier, as in ^[a-z0-9-]{1,64}$"

_OVER_BUDGET = REGEX_COST_BUDGET + 1
_ATOMS = ("LITERAL", "NOT_LITERAL", "IN", "ANY", "CATEGORY")
_REPEATS = ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")
_STRING_START = ("AT_BEGINNING", "AT_BEGINNING_STRING")
_COMMENT_OPENER = ("(", "?", "#")
_OUTRIGHT = {
    "GROUPREF": "backreference",
    "GROUPREF_EXISTS": "conditional group",
    "ASSERT": "lookahead or lookbehind",
    "ASSERT_NOT": "lookahead or lookbehind",
}


class _Rejected(Exception):
    """The pattern uses a construct the cost model refuses."""


def regex_rejection(pattern: Any) -> str | None:
    """None for an accepted pattern; otherwise the reason and the rewrite, ready for an error message."""
    try:
        reason = _rejection_reason(pattern)
    except _Rejected as rejected:
        reason = str(rejected)
    except Exception as error:  # Any parser or analyser failure is a rejection, never a traceback.
        reason = f"pattern cannot be analysed ({type(error).__name__})"
    return None if reason is None else f"{reason}; {REWRITE_HINT}"


def is_safe_regex(pattern: Any) -> bool:
    """True only for a pattern the parser accepts and whose estimated cost fits the budget."""
    return regex_rejection(pattern) is None


def _rejection_reason(pattern: Any) -> str | None:
    if not isinstance(pattern, str):
        return "pattern is not text"
    if len(pattern) > MAX_REGEX_LENGTH:
        return f"pattern longer than {MAX_REGEX_LENGTH} characters"
    if _regex_parser is None:
        return "regular expression parser unavailable in this interpreter"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = _regex_parser.parse(pattern)
        re.compile(pattern)
    if _has_inline_comment(pattern):
        return "inline comment"
    if _deepest_group(pattern) > MAX_GROUP_DEPTH:
        return f"groups nested deeper than {MAX_GROUP_DEPTH} levels"
    cost = _search_cost(tree, _global_flags(tree))
    if cost > REGEX_COST_BUDGET:
        return f"estimated cost above the budget of {REGEX_COST_BUDGET}"
    return None


def _has_inline_comment(pattern: str) -> bool:
    """Reads the parser's own tokens, where an escaped parenthesis is a different token.

    The parser drops comments from the tree, so this is the only place they can be seen.
    A character class holding `(?#` in this order is refused too, which errs on the safe side.
    """
    source = _regex_parser.Tokenizer(pattern)
    recent: tuple[Any, ...] = ()
    while True:
        token = source.get()
        if token is None:
            return False
        recent = (recent + (token,))[-3:]
        if recent == _COMMENT_OPENER:
            return True


def _deepest_group(pattern: str) -> int:
    """Deepest nesting of parentheses of any kind, read from the parser's tokens outside character classes.

    The parser drops a plain non-capturing group from the tree, so the tree alone cannot count every level.
    The pattern has already been parsed, so classes and groups are balanced here.
    """
    source = _regex_parser.Tokenizer(pattern)
    depth = deepest = 0
    while True:
        token = source.get()
        if token is None:
            return deepest
        if token == "[":
            source.match("^")
            member = source.get()  # The first member may be a literal `]`.
            while member is not None:
                member = source.get()
                if member == "]":
                    break
        elif token == "(":
            depth += 1
            deepest = max(deepest, depth)
        elif token == ")":
            depth -= 1


def _global_flags(tree: Any) -> int:
    state = getattr(tree, "state", None) or tree.pattern
    return int(state.flags)


def _search_cost(tree: Any, flags: int) -> int:
    """starts x choices x length of one search over the largest evaluated value, capped just above the budget."""
    if flags & re.VERBOSE:
        raise _Rejected("verbose flag")
    items = list(tree)
    choices, length = _sequence_cost(items, 0)
    starts = 1 if _is_anchored(items, flags) else MAX_REGEX_INPUT_CHARS
    return _capped(starts * choices * max(length, 1))


def _is_anchored(items: list[Any], flags: int) -> bool:
    """True when the single top-level alternative begins with `^` or `\\A` and `^` cannot match after a newline."""
    if flags & re.MULTILINE or not items:
        return False
    name, argument = items[0]
    return str(name) == "AT" and str(argument) in _STRING_START


def _capped(value: int) -> int:
    return min(value, _OVER_BUDGET)


def _sequence_cost(items: list[Any], depth: int) -> tuple[int, int]:
    """A sequence multiplies the choices of its items and adds their lengths; depth counts the enclosing groups."""
    choices, length = 1, 0
    for name, argument in items:
        item_choices, item_length = _node_cost(str(name), argument, depth)
        choices = _capped(choices * item_choices)
        length = _capped(length + item_length)
    return choices, length


def _node_cost(name: str, argument: Any, depth: int) -> tuple[int, int]:
    if name in _ATOMS or name == "AT":
        return 1, 1
    if name == "BRANCH":
        return _branch_cost(argument[1], depth)
    if name == "SUBPATTERN":
        if argument[1] & re.VERBOSE:
            raise _Rejected("verbose flag")
        return _group_cost(argument[3], depth)
    if name == "ATOMIC_GROUP":
        return _group_cost(argument, depth)
    if name in _REPEATS:
        return _repeat_cost(argument[0], argument[1], argument[2], depth)
    raise _Rejected(_OUTRIGHT.get(name, f"unsupported construct {name}"))


def _group_cost(body: Any, depth: int) -> tuple[int, int]:
    """Any group, capturing or not, costs one step each time it is entered and counts as one nesting level."""
    if depth >= MAX_GROUP_DEPTH:
        raise _Rejected(f"groups nested deeper than {MAX_GROUP_DEPTH} levels")
    choices, length = _sequence_cost(list(body), depth + 1)
    return choices, _capped(length + 1)


def _branch_cost(alternatives: list[Any], depth: int) -> tuple[int, int]:
    """An alternation chooses one alternative; the choices inside every alternative still multiply."""
    choices, longest = len(alternatives), 0
    for alternative in alternatives:
        inner_choices, inner_length = _sequence_cost(list(alternative), depth)
        choices = _capped(choices * inner_choices)
        longest = max(longest, inner_length)
    return choices, longest


def _repeat_cost(least: int, most: int, body: Any, depth: int) -> tuple[int, int]:
    items = list(body)
    if most > 1 and _min_width(items) == 0:
        raise _Rejected("repetition of a body that can match the empty string")
    single_atom = len(items) == 1 and str(items[0][0]) in _ATOMS
    if least == most:
        body_choices, body_length = _sequence_cost(items, depth)
        iteration = body_length if single_atom else body_length + 1
        return _capped_power(body_choices, least), _capped(least * iteration)
    if not single_atom:
        raise _Rejected("variable repetition of a group or of more than one character")
    most = min(most, MAX_REGEX_INPUT_CHARS)
    return max(most - least + 1, 1), most


def _min_width(items: list[Any]) -> int:
    """Fewest characters the items consume; an engine loop over an empty body costs time the length cannot see."""
    width = 0
    for op, argument in items:
        name = str(op)
        if name in _ATOMS:
            width += 1
        elif name == "BRANCH":
            width += min(_min_width(list(alternative)) for alternative in argument[1])
        elif name == "SUBPATTERN":
            width += _min_width(list(argument[3]))
        elif name == "ATOMIC_GROUP":
            width += _min_width(list(argument))
        elif name in _REPEATS:
            width += min(argument[0], 1) * _min_width(list(argument[2]))
    return width


def _capped_power(base: int, exponent: int) -> int:
    """base ** exponent, without multiplying past the budget."""
    if base <= 1 or exponent == 0:
        return 1
    result = 1
    for _ in range(exponent):
        result *= base
        if result > REGEX_COST_BUDGET:
            return _OVER_BUDGET
    return result
