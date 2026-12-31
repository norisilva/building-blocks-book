"""Hostile configuration matrix: the loader and the published schema must agree."""

from __future__ import annotations

import itertools
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from communication.config.loader import ConfigurationError, validate_config
from communication.domain.regex_safety import UnsafePatternError, ensure_safe_pattern
from communication.domain.templating import MAX_REGEX_INPUT_CHARS, matches_specification
from tests.schema_validator import schema_errors

BLOCK_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((BLOCK_ROOT / "contracts" / "config.schema.json").read_text(encoding="utf-8"))
AWS_WIRING = {
    "backend": "aws_sqs_sns",
    "queue_urls": {"a.in": "https://sqs.example/q"},
    "dlq_urls": {"a.in": "https://sqs.example/dlq"},
    "topic_arns": {"a.out": "arn:aws:sns:us-east-1:000000000000:a-out"},
}


def base_config() -> dict[str, Any]:
    return {
        "subscription": "comm",
        "source": {"topic": "a.in"},
        "output": {"topic": "a.out", "event_type": "ex.msg.sent.v1"},
        "templates_dir": "templates",
        "channels": {"email": {"recipient_path": "$.email"}},
        "rules": [{"template": "t", "channels": ["email"]}],
    }


def mutated(path: str, value: Any) -> dict[str, Any]:
    """Return the base config with `value` set at a dotted path (integers index lists)."""
    config = base_config()
    node: Any = config
    *parents, last = path.split(".")
    for key in parents:
        index = int(key) if isinstance(node, list) else key
        if isinstance(node, dict) and index not in node:
            node[index] = {}
        node = node[index]
    node[int(last) if isinstance(node, list) else last] = value
    return config


def without(key: str) -> dict[str, Any]:
    config = base_config()
    del config[key]
    return config


# Cases the JSON Schema can express: both verdicts must be identical.
STRUCTURAL_CASES: list[tuple[str, Any, bool]] = [
    ("base config", base_config(), True),
    ("root is a list", [], False),
    ("root is a string", "config", False),
    ("unknown root key", mutated("extra", 1), False),
    ("missing subscription", without("subscription"), False),
    ("missing source", without("source"), False),
    ("missing output", without("output"), False),
    ("missing templates_dir", without("templates_dir"), False),
    ("missing channels", without("channels"), False),
    ("missing rules", without("rules"), False),
    ("subscription uppercase", mutated("subscription", "Comm"), False),
    ("subscription trailing newline", mutated("subscription", "comm\n"), False),
    ("subscription as number", mutated("subscription", 7), False),
    ("templates_dir empty", mutated("templates_dir", ""), False),
    ("templates_dir as number", mutated("templates_dir", 1), False),
    ("external templates flag as integer", mutated("allow_external_templates_dir", 1), False),
    ("external templates flag false", mutated("allow_external_templates_dir", False), True),
    ("match_strategy unknown", mutated("match_strategy", "best_match"), False),
    ("match_strategy as list", mutated("match_strategy", ["first_match"]), False),
    ("on_missing_variable unknown", mutated("on_missing_variable", "ignore"), False),
    # polling
    ("polling is a list", mutated("polling", []), False),
    ("polling is null", mutated("polling", None), False),
    ("unknown key in polling", mutated("polling.interval", 1), False),
    ("polling max_messages ok", mutated("polling.max_messages", 10), True),
    ("polling max_messages zero", mutated("polling.max_messages", 0), False),
    ("polling max_messages too high", mutated("polling.max_messages", 101), False),
    ("polling max_messages boolean", mutated("polling.max_messages", True), False),
    ("polling max_messages fraction", mutated("polling.max_messages", 1.5), False),
    ("polling max_messages overflow", mutated("polling.max_messages", 10**400), False),
    ("polling wait_seconds negative", mutated("polling.wait_seconds", -1), False),
    ("polling wait_seconds too high", mutated("polling.wait_seconds", 21), False),
    ("polling wait_seconds string", mutated("polling.wait_seconds", "5"), False),
    ("polling wait_seconds nan", mutated("polling.wait_seconds", float("nan")), False),
    ("polling wait_seconds infinity", mutated("polling.wait_seconds", float("inf")), False),
    # resilience
    ("unknown key in resilience", mutated("resilience.retries", 3), False),
    ("backoff strategy unknown", mutated("resilience.backoff_strategy", "fibonacci"), False),
    ("backoff strategy as list", mutated("resilience.backoff_strategy", ["linear"]), False),
    ("backoff strategy linear", mutated("resilience.backoff_strategy", "linear"), True),
    ("initial pause zero", mutated("resilience.initial_pause_seconds", 0), False),
    ("max pause overflow", mutated("resilience.max_pause_seconds", 10**400), False),
    ("max pause too high", mutated("resilience.max_pause_seconds", 3601), False),
    ("single read as integer", mutated("resilience.single_read_on_recovery", 0), False),
    ("single read as string", mutated("resilience.single_read_on_recovery", "false"), False),
    ("single read false", mutated("resilience.single_read_on_recovery", False), True),
    # transport
    ("unknown key in transport", mutated("transport.proxy", "x"), False),
    ("backend unknown", mutated("transport.backend", "kafka"), False),
    ("backend as boolean", mutated("transport.backend", True), False),
    ("transport url ok", mutated("transport.url", "http://127.0.0.1:8090"), True),
    ("transport url file scheme", mutated("transport.url", "file:///etc/passwd"), False),
    ("transport url without scheme", mutated("transport.url", "localhost:8090"), False),
    ("transport url as number", mutated("transport.url", 8090), False),
    ("max_deliveries zero", mutated("transport.max_deliveries", 0), False),
    ("max_deliveries boolean", mutated("transport.max_deliveries", True), False),
    ("visibility too low", mutated("transport.visibility_timeout_seconds", 0), False),
    ("region invalid", mutated("transport.aws_region", "us/east"), False),
    ("region ok", mutated("transport.aws_region", "sa-east-1"), True),
    ("endpoint null", mutated("transport.aws_endpoint_url", None), True),
    ("endpoint as number", mutated("transport.aws_endpoint_url", 4566), False),
    ("local_emulator as integer", mutated("transport.local_emulator", 1), False),
    ("queue_urls as list", mutated("transport.queue_urls", []), False),
    ("queue_urls bad topic name", mutated("transport.queue_urls", {"Bad Topic": "https://q"}), False),
    ("queue_urls locator as number", mutated("transport.queue_urls", {"a.in": 5}), False),
    ("queue_urls blank locator", mutated("transport.queue_urls", {"a.in": "  "}), False),
    ("dlq_urls locator as null", mutated("transport.dlq_urls", {"a.in": None}), False),
    ("topic_arns locator as list", mutated("transport.topic_arns", {"a.out": []}), False),
    ("aws backend fully wired", mutated("transport", AWS_WIRING), True),
    # source and output
    ("source is a string", mutated("source", "a.in"), False),
    ("unknown key in source", mutated("source.queue", "x"), False),
    ("source topic missing", mutated("source", {}), False),
    ("source topic uppercase", mutated("source.topic", "A.IN"), False),
    ("unknown key in output", mutated("output.partition", 1), False),
    ("output event_type missing", mutated("output", {"topic": "a.out"}), False),
    ("output event_type without version", mutated("output.event_type", "ex.msg.sent"), False),
    ("output on_no_subscriber unknown", mutated("output.on_no_subscriber", "drop"), False),
    ("output on_no_subscriber continue", mutated("output.on_no_subscriber", "continue"), True),
    # channels
    ("channels empty", mutated("channels", {}), False),
    ("channels is a list", mutated("channels", ["email"]), False),
    ("channel name uppercase", mutated("channels", {"Email": {"recipient_path": "$.email"}}), False),
    ("channel is a string", mutated("channels.email", "$.email"), False),
    ("unknown key in channel", mutated("channels.email.sender", "x"), False),
    ("channel without recipient_path", mutated("channels.email", {}), False),
    ("recipient_path not a path", mutated("channels.email.recipient_path", "email"), False),
    ("recipient_path as number", mutated("channels.email.recipient_path", 1), False),
    ("format unknown", mutated("channels.email.format", "html"), False),
    ("max_length ok", mutated("channels.email.max_length", 160), True),
    ("max_length null", mutated("channels.email.max_length", None), True),
    ("max_length zero", mutated("channels.email.max_length", 0), False),
    ("max_length above ceiling", mutated("channels.email.max_length", 100_001), False),
    ("max_length boolean", mutated("channels.email.max_length", True), False),
    ("max_length overflow", mutated("channels.email.max_length", 10**400), False),
    ("metadata as list", mutated("channels.email.metadata", []), False),
    ("metadata ok", mutated("channels.email.metadata", {"priority": "high"}), True),
    # rules
    ("rules empty", mutated("rules", []), False),
    ("rules is an object", mutated("rules", {}), False),
    ("rule is a string", mutated("rules.0", "t"), False),
    ("unknown key in rule", mutated("rules.0.priority", 1), False),
    ("rule template uppercase", mutated("rules.0.template", "T"), False),
    ("rule template path traversal", mutated("rules.0.template", "../t"), False),
    ("rule without channels", mutated("rules.0", {"template": "t"}), False),
    ("rule channels empty", mutated("rules.0.channels", []), False),
    ("rule channels item as list", mutated("rules.0.channels", [["email"]]), False),
    ("rule channels item as object", mutated("rules.0.channels", [{"name": "email"}]), False),
    ("rule channels as string", mutated("rules.0.channels", "email"), False),
    # when
    ("when null", mutated("rules.0.when", None), True),
    ("when eq", mutated("rules.0.when", {"path": "$.decision", "eq": "approved"}), True),
    ("when regex", mutated("rules.0.when", {"path": "$.decision", "regex": "^appr"}), True),
    ("when nested", mutated("rules.0.when", {"all": [{"not": {"path": "$.a", "exists": True}}, {"any": [{"path": "@.type", "in": [1]}]}]}), True),
    ("when empty object", mutated("rules.0.when", {}), False),
    ("when is a list", mutated("rules.0.when", []), False),
    ("when unknown operator", mutated("rules.0.when", {"path": "$.a", "like": "x"}), False),
    ("when two operators", mutated("rules.0.when", {"path": "$.a", "eq": 1, "neq": 2}), False),
    ("when without path", mutated("rules.0.when", {"eq": 1}), False),
    ("when only path", mutated("rules.0.when", {"path": "$.a"}), False),
    ("when bad path", mutated("rules.0.when", {"path": "a.b", "eq": 1}), False),
    ("when all empty", mutated("rules.0.when", {"all": []}), False),
    ("when all with extra key", mutated("rules.0.when", {"all": [{"path": "$.a", "eq": 1}], "path": "$.a"}), False),
    ("when in not a list", mutated("rules.0.when", {"path": "$.a", "in": "x"}), False),
    ("when exists as integer", mutated("rules.0.when", {"path": "$.a", "exists": 1}), False),
    ("when gt as string", mutated("rules.0.when", {"path": "$.a", "gt": "1"}), False),
    ("when gt as boolean", mutated("rules.0.when", {"path": "$.a", "gt": True}), False),
    ("when regex as number", mutated("rules.0.when", {"path": "$.a", "regex": 1}), False),
    ("when regex too long", mutated("rules.0.when", {"path": "$.a", "regex": "a" * 257}), False),
]

# Cases only the loader can judge (cross-field, file system, regex analysis): the loader rejects.
SEMANTIC_REJECTIONS: list[tuple[str, Any]] = [
    ("output topic equals source topic", mutated("output.topic", "a.in")),
    ("initial pause above max pause", mutated("resilience", {"initial_pause_seconds": 10, "max_pause_seconds": 5})),
    ("rule references undeclared channel", mutated("rules.0.channels", ["sms"])),
    ("aws backend without wiring", mutated("transport.backend", "aws_sqs_sns")),
    ("when regex invalid", mutated("rules.0.when", {"path": "$.a", "regex": "("})),
    ("when regex nested quantifier", mutated("rules.0.when", {"path": "$.a", "regex": "^(a+)+$"})),
    ("when regex alternation repeated", mutated("rules.0.when", {"path": "$.a", "regex": "(a|aa)*b"})),
    ("when regex backreference", mutated("rules.0.when", {"path": "$.a", "regex": r"(a)\1"})),
    ("templates_dir escapes upward", mutated("templates_dir", "../outside")),
    ("templates_dir escapes through a nested path", mutated("templates_dir", "templates/../../outside")),
]


def deeply_nested_when(depth: int) -> dict[str, Any]:
    spec: dict[str, Any] = {"path": "$.a", "eq": 1}
    for _ in range(depth):
        spec = {"not": spec}
    return spec


class TestLoaderAndSchemaAgree(unittest.TestCase):
    def setUp(self) -> None:
        self.base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def loader_accepts(self, raw: Any) -> bool:
        try:
            validate_config(raw, {}, base_dir=self.base_dir)
        except ConfigurationError:
            return False
        return True

    def test_structural_cases_have_identical_verdicts(self) -> None:
        for label, raw, expected in STRUCTURAL_CASES:
            with self.subTest(label):
                self.assertEqual(self.loader_accepts(raw), expected, "loader verdict")
                self.assertEqual(not schema_errors(raw, SCHEMA), expected, "schema verdict")

    def test_semantic_cases_are_rejected_by_the_loader(self) -> None:
        for label, raw in SEMANTIC_REJECTIONS:
            with self.subTest(label):
                self.assertFalse(self.loader_accepts(raw))

    def test_loader_never_raises_anything_but_configuration_error(self) -> None:
        hostile = [raw for _, raw, _ in STRUCTURAL_CASES] + [raw for _, raw in SEMANTIC_REJECTIONS]
        hostile.append(mutated("rules.0.when", deeply_nested_when(5000)))
        for raw in hostile:
            try:
                validate_config(raw, {}, base_dir=self.base_dir)
            except ConfigurationError:
                pass

    def test_deeply_nested_when_is_rejected(self) -> None:
        self.assertFalse(self.loader_accepts(mutated("rules.0.when", deeply_nested_when(5000))))
        self.assertTrue(self.loader_accepts(mutated("rules.0.when", deeply_nested_when(8))))

    def test_every_nested_object_of_the_schema_is_closed(self) -> None:
        open_objects = [path for path, node in walk_objects(SCHEMA, "$") if "additionalProperties" not in node]
        self.assertEqual(open_objects, [])

    def test_shipped_example_is_valid_for_both(self) -> None:
        example = json.loads((BLOCK_ROOT / "examples" / "minimal.config.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_errors(example, SCHEMA), [])
        validate_config(example, {}, base_dir=BLOCK_ROOT / "examples")


def walk_objects(node: Any, path: str):
    """Yield every sub-schema that declares `"type": "object"`, except free-form metadata."""
    if isinstance(node, dict):
        if node.get("type") == "object" and not path.endswith(".metadata"):
            yield path, node
        for key, child in node.items():
            yield from walk_objects(child, f"{path}.{key}")
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from walk_objects(child, f"{path}[{index}]")


class TestTemplatesDirConfinement(unittest.TestCase):
    def setUp(self) -> None:
        self.base_dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_relative_dir_resolves_inside_the_config_tree(self) -> None:
        config = validate_config(base_config(), {}, base_dir=self.base_dir)
        self.assertEqual(Path(config["templates_dir"]), self.base_dir / "templates")

    def test_absolute_path_is_rejected_by_default(self) -> None:
        outside = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        with self.assertRaisesRegex(ConfigurationError, "templates_dir"):
            validate_config(mutated("templates_dir", str(outside)), {}, base_dir=self.base_dir)

    def test_absolute_path_is_accepted_with_the_explicit_flag(self) -> None:
        outside = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        raw = mutated("templates_dir", str(outside))
        raw["allow_external_templates_dir"] = True
        self.assertEqual(Path(validate_config(raw, {}, base_dir=self.base_dir)["templates_dir"]), outside)

    def test_upward_escape_is_accepted_only_with_the_explicit_flag(self) -> None:
        raw = mutated("templates_dir", "../shared")
        with self.assertRaises(ConfigurationError):
            validate_config(raw, {}, base_dir=self.base_dir)
        raw["allow_external_templates_dir"] = True
        self.assertEqual(Path(validate_config(raw, {}, base_dir=self.base_dir)["templates_dir"]), self.base_dir.parent / "shared")


POLYNOMIAL_PATTERNS = (
    r"\d+\d+\d+\d+\d+\d+\d+\d+\d+\d+x",
    ".*.*.*.*.*.*.*.*=x",
    "a*a*a*a*a*a*a*a*a*b",
    r"\s*\s*\s*\s*\s*\s*\s*\s*\s*\s*$x",
    "a*a*b",
    "a{1,}a{2,}b",
    ".*?.*?=x",
    "^a*a*a*b",
    "(?m)^a*a*b",
    "^a*a*b|c*c*d",
    "(a|a)" * 20 + "b",
    "a?" * 30 + "b",
    "a{0,90}a{0,90}a{0,90}b",
    "(?:ab)*(?:ab)*c",
    "(a?b?c?d?e?f?g?h?)?" * 3 + "z",
)
REPEATED_PIECES = ("a*", "[ab]+", r"\d{2,}", ".*?", "(?:ab)+", "x", r"\d{4}", "[*+]")
UNBOUNDED_PIECES = REPEATED_PIECES[:5]


def is_safe(pattern: str) -> bool:
    try:
        ensure_safe_pattern(pattern)
    except UnsafePatternError:
        return False
    return True


class TestRegexSafety(unittest.TestCase):
    def setUp(self) -> None:
        self.base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_safe_patterns_pass(self) -> None:
        ordinary = (
            "^appr", "^[a-z]{1,64}@[a-z]{1,64}", "^(ok|no)$", r"^\d{3}-\d{2}$", "(?i)^abc", r"\Aorder-\d{1,12}-", "^[(+*]{1,64}x",
            r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$", "colou?r", "a{", "x{2}?y", r"^\d{1,12}(\.\d{1,6}|)$",
        )
        for pattern in ordinary:
            with self.subTest(pattern):
                ensure_safe_pattern(pattern)

    def test_risky_patterns_are_rejected(self) -> None:
        for pattern in ("(a+)+$", "(a|aa)*b", "(a*)*", r"(a)\1", "(", "a" * 257, "((a+)b)+"):
            with self.subTest(pattern[:20]):
                with self.assertRaises(UnsafePatternError):
                    ensure_safe_pattern(pattern)

    def test_patterns_that_backtrack_polynomially_are_rejected_by_the_loader(self) -> None:
        for pattern in POLYNOMIAL_PATTERNS:
            with self.subTest(pattern[:30]):
                self.assertFalse(is_safe(pattern))
                raw = mutated("rules.0.when", {"path": "$.a", "regex": pattern})
                with self.assertRaises(ConfigurationError):
                    validate_config(raw, {}, base_dir=self.base_dir)

    def test_accepted_patterns_have_no_unbounded_quantifier(self) -> None:
        accepted = 0
        for anchor in ("", "^"):
            for pieces in itertools.product(REPEATED_PIECES, repeat=3):
                pattern = anchor + "".join(pieces)
                if not is_safe(pattern):
                    continue
                accepted += 1
                unbounded = sum(piece in UNBOUNDED_PIECES for piece in pieces)
                with self.subTest(pattern):
                    self.assertEqual(unbounded, 0)
        self.assertGreater(accepted, 50)

    def test_costliest_accepted_patterns_stay_fast_on_the_largest_value(self) -> None:
        cases = (
            ("^.{0,1000}=x", "a"), (r"^\s{0,1000}$x", " "), ("^a{0,1000}b", "a"),
            ("a?a?a?b", "a"), ("^[ab]{1,1000}c", "a"), ("(?:ab){100}c", "ab"),
        )
        for pattern, unit in cases:
            with self.subTest(pattern):
                ensure_safe_pattern(pattern)
                text = (unit * MAX_REGEX_INPUT_CHARS)[:MAX_REGEX_INPUT_CHARS]
                started = time.monotonic()
                self.assertFalse(matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": text}}))
                self.assertLess(time.monotonic() - started, 5.0)

    def test_values_longer_than_the_cap_do_not_match(self) -> None:
        spec = {"path": "$.text", "regex": "a"}
        at_cap = {"data": {"text": "a" * MAX_REGEX_INPUT_CHARS}}
        over_cap = {"data": {"text": "a" * (MAX_REGEX_INPUT_CHARS + 1)}}
        self.assertTrue(matches_specification(spec, at_cap))
        self.assertFalse(matches_specification(spec, over_cap))

    def test_accepted_pattern_is_fast_on_the_largest_input(self) -> None:
        text = "a" * (MAX_REGEX_INPUT_CHARS - 1) + "!"
        started = time.monotonic()
        self.assertFalse(matches_specification({"path": "$.text", "regex": "^[a-z]+$"}, {"data": {"text": text}}))
        self.assertLess(time.monotonic() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
