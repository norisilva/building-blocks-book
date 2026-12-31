"""Hostile configuration matrix: loader and JSON Schema must agree."""

from __future__ import annotations

import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from ingestion.config.loader import ConfigurationError, load_config, parse_port, validate_config
from ingestion.domain.regex_safety import MAX_REGEX_INPUT_LENGTH, is_safe_regex
from ingestion.domain.specification import matches_specification

from tests.schema_validator import is_valid

BLOCK_DIR = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((BLOCK_DIR / "contracts" / "config.schema.json").read_text(encoding="utf-8"))


def base_config() -> dict[str, Any]:
    return {
        "subscription": "product-example",
        "transport": {"url": "http://127.0.0.1:8090"},
        "polling": {},
        "resilience": {},
        "inputs": [
            {
                "topic": "orders.channel-a",
                "event_type": "example.analysis.requested.v1",
                "mapping": {"order_id": "$.order.id"},
            }
        ],
        "destination": {"url": "http://127.0.0.1:8200/v1/events", "headers": {"X-Tenant": "a"}},
        "output": {"topic": "analyses.decided", "event_type": "example.analysis.decided.v1"},
        "idempotency": {"url": "http://127.0.0.1:8100"},
    }


def with_value(path: tuple[Any, ...], value: Any) -> dict[str, Any]:
    config = base_config()
    node: Any = config
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return config


def nested_mapping(levels: int) -> dict[str, Any]:
    mapping: dict[str, Any] = {"a": "$.a"}
    for _ in range(levels - 1):
        mapping = {"a": mapping}
    return mapping


def loader_accepts(config: Any) -> bool:
    try:
        validate_config(copy.deepcopy(config), {})
    except ConfigurationError:
        return False
    return True


# (label, path, value): every case is judged by the loader and by the schema.
STRUCTURAL_REJECTS: list[tuple[str, tuple[Any, ...], Any]] = [
    ("unknown root key", ("extra",), 1),
    ("unknown transport key", ("transport", "extra"), 1),
    ("unknown polling key", ("polling", "extra"), 1),
    ("unknown resilience key", ("resilience", "extra"), 1),
    ("unknown input key", ("inputs", 0, "extra"), 1),
    ("unknown destination key", ("destination", "extra"), 1),
    ("unknown output key", ("output", "extra"), 1),
    ("unknown idempotency key", ("idempotency", "extra"), 1),
    ("boolean as integer", ("transport", "max_deliveries"), True),
    ("boolean as number", ("polling", "wait_seconds"), False),
    ("integer as boolean", ("resilience", "single_read_on_recovery"), 1),
    ("string as boolean", ("resilience", "single_read_on_recovery"), "false"),
    ("string as boolean flag", ("transport", "local_emulator"), "true"),
    ("huge integer", ("transport", "max_deliveries"), 10**400),
    ("huge number", ("destination", "timeout_seconds"), 10**400),
    ("infinite number", ("polling", "wait_seconds"), float("inf")),
    ("not a number", ("polling", "wait_seconds"), float("nan")),
    ("fractional integer", ("polling", "max_messages"), 2.5),
    ("zero deliveries", ("transport", "max_deliveries"), 0),
    ("string number", ("polling", "max_messages"), "10"),
    ("unknown backend", ("transport", "backend"), "kafka"),
    ("backend wrong type", ("transport", "backend"), ["http"]),
    ("unknown backoff", ("resilience", "backoff_strategy"), "fibonacci"),
    ("unknown on_no_subscriber", ("output", "on_no_subscriber"), "drop"),
    ("unknown on_unavailable", ("idempotency", "on_unavailable"), "ignore"),
    ("subscription with newline", ("subscription",), "product\n"),
    ("subscription upper case", ("subscription",), "Product"),
    ("input topic with newline", ("inputs", 0, "topic"), "orders\n"),
    ("event type without version", ("inputs", 0, "event_type"), "example.analysis.requested"),
    ("output topic with space", ("output", "topic"), "analyses decided"),
    ("subject not a path", ("inputs", 0, "subject"), "order.id"),
    ("key_path not a path", ("idempotency", "key_path"), "$..id"),
    ("url with other scheme", ("destination", "url"), "ftp://host/x"),
    ("url without host", ("destination", "url"), "http:///v1"),
    ("url with space", ("transport", "url"), "http://host/a b"),
    ("url with line break", ("destination", "health_url"), "http://host/\r\nX: y"),
    ("url non ascii", ("idempotency", "url"), "http://h\u00f3st/"),
    ("url wrong type", ("destination", "url"), 8080),
    ("endpoint url invalid", ("transport", "aws_endpoint_url"), "localhost:4566"),
    ("region invalid", ("transport", "aws_region"), "us east"),
    ("region wrong type", ("transport", "aws_region"), 1),
    ("header value with CRLF", ("destination", "headers"), {"X-A": "a\r\nX-B: b"}),
    ("header name with CRLF", ("destination", "headers"), {"X-A\r\nX-B": "a"}),
    ("header name with colon", ("destination", "headers"), {"X:A": "a"}),
    ("header name empty", ("destination", "headers"), {"": "a"}),
    ("header value non ascii", ("destination", "headers"), {"X-A": "\u00e7"}),
    ("header value wrong type", ("destination", "headers"), {"X-A": 1}),
    ("queue url empty", ("transport", "queue_urls"), {"orders.channel-a": ""}),
    ("queue map key not a topic", ("transport", "dlq_urls"), {"Not A Topic": "http://q"}),
    ("inputs empty", ("inputs",), []),
    ("input not an object", ("inputs", 0), "orders"),
    ("mapping empty", ("inputs", 0, "mapping"), {}),
    ("mapping field name invalid", ("inputs", 0, "mapping"), {"a b": "$.x"}),
    ("when empty", ("inputs", 0, "when"), {}),
    ("when unknown operator", ("inputs", 0, "when"), {"path": "$.a", "like": "x"}),
    ("when two operators", ("inputs", 0, "when"), {"path": "$.a", "eq": 1, "neq": 2}),
    ("when without path", ("inputs", 0, "when"), {"eq": 1}),
    ("when empty all", ("inputs", 0, "when"), {"all": []}),
    ("when all with extra key", ("inputs", 0, "when"), {"all": [{"path": "$.a", "eq": 1}], "path": "$.a"}),
    ("when nested invalid", ("inputs", 0, "when"), {"not": {"any": [{"path": "a", "eq": 1}]}}),
    ("when exists not boolean", ("inputs", 0, "when"), {"path": "$.a", "exists": 1}),
    ("when gt boolean", ("inputs", 0, "when"), {"path": "$.a", "gt": True}),
    ("when in not a list", ("inputs", 0, "when"), {"path": "$.a", "in": "abc"}),
    ("when regex not a string", ("inputs", 0, "when"), {"path": "$.a", "regex": 5}),
    ("when regex too long", ("inputs", 0, "when"), {"path": "$.a", "regex": "a" * 257}),
    ("mapping $const with another key", ("inputs", 0, "mapping"), {"a": {"$const": 1, "$transforms": []}}),
    ("mapping $path with $coalesce", ("inputs", 0, "mapping"), {"a": {"$path": "$.a", "$coalesce": ["$.b"]}}),
    ("mapping $coalesce with $concat", ("inputs", 0, "mapping"), {"a": {"$coalesce": ["$.a"], "$concat": ["$.b"]}}),
    ("mapping $path with $separator", ("inputs", 0, "mapping"), {"a": {"$path": "$.a", "$separator": "-"}}),
    ("mapping $concat with $default", ("inputs", 0, "mapping"), {"a": {"$concat": ["$.a"], "$default": 1}}),
    ("mapping unknown transform", ("inputs", 0, "mapping"), {"a": {"$path": "$.a", "$transforms": ["nope"]}}),
    ("mapping transform not a string", ("inputs", 0, "mapping"), {"a": {"$path": "$.a", "$transforms": [1]}}),
    ("mapping transforms not a list", ("inputs", 0, "mapping"), {"a": {"$coalesce": ["$.a"], "$transforms": "trim"}}),
    ("mapping unknown directive", ("inputs", 0, "mapping"), {"a": {"$nope": 1}}),
    ("mapping directive mixed with a field", ("inputs", 0, "mapping"), {"a": {"$path": "$.a", "b": "$.b"}}),
    ("mapping nested mix", ("inputs", 0, "mapping"), {"a": {"b": "$.b", "$const": 1}}),
    ("mapping nested empty", ("inputs", 0, "mapping"), {"a": {}}),
    ("mapping nested invalid leaf", ("inputs", 0, "mapping"), {"a": {"b": {"c": {"$nope": 1}}}}),
    ("mapping nested field name invalid", ("inputs", 0, "mapping"), {"a": {"b c": "$.x"}}),
    ("mapping leaf not a path", ("inputs", 0, "mapping"), {"a": "order.id"}),
    ("mapping leaf wrong type", ("inputs", 0, "mapping"), {"a": 1}),
    ("mapping leaf null", ("inputs", 0, "mapping"), {"a": None}),
    ("mapping leaf list", ("inputs", 0, "mapping"), {"a": ["$.a"]}),
    ("mapping $path not a path", ("inputs", 0, "mapping"), {"a": {"$path": "a"}}),
    ("mapping $path wrong type", ("inputs", 0, "mapping"), {"a": {"$path": 1}}),
    ("mapping $coalesce empty", ("inputs", 0, "mapping"), {"a": {"$coalesce": []}}),
    ("mapping $coalesce not a list", ("inputs", 0, "mapping"), {"a": {"$coalesce": "$.a"}}),
    ("mapping $coalesce item not a path", ("inputs", 0, "mapping"), {"a": {"$coalesce": ["$.a", "b"]}}),
    ("mapping $concat empty", ("inputs", 0, "mapping"), {"a": {"$concat": []}}),
    ("mapping $concat not a list", ("inputs", 0, "mapping"), {"a": {"$concat": "$.a"}}),
    ("mapping $separator not a string", ("inputs", 0, "mapping"), {"a": {"$concat": ["$.a"], "$separator": 1}}),
    ("batch size above any backend", ("inputs", 0, "batch_size"), 101),
    ("visibility below minimum", ("inputs", 0, "visibility_timeout_seconds"), 0),
]

STRUCTURAL_ACCEPTS: list[tuple[str, tuple[Any, ...], Any]] = [
    ("integral float for integer", ("polling", "max_messages"), 5.0),
    ("explicit null subject", ("inputs", 0, "subject"), None),
    ("explicit null when", ("inputs", 0, "when"), None),
    ("explicit null idempotency", ("idempotency",), None),
    ("explicit null key_path", ("idempotency", "key_path"), None),
    ("explicit null health_url", ("destination", "health_url"), None),
    ("explicit null endpoint", ("transport", "aws_endpoint_url"), None),
    ("regex operator", ("inputs", 0, "when"), {"path": "$.a", "regex": "^[a-z]+-[0-9]{2}$"}),
    ("compound when", ("inputs", 0, "when"), {"all": [{"path": "$.a", "in": [1, 2]}, {"not": {"path": "@.id", "exists": False}}]}),
    ("https with port and query", ("destination", "url"), "https://host.example:8443/v1/events?x=1"),
    ("ipv6 url", ("transport", "url"), "http://[::1]:8090"),
    ("strict boolean", ("resilience", "single_read_on_recovery"), False),
    ("nested mapping", ("inputs", 0, "mapping"), {"contact": {"email": {"$path": "$.e", "$default": None}}}),
    ("mapping $const of any type", ("inputs", 0, "mapping"), {"a": {"$const": {"$nope": [1, None]}}, "b": {"$const": None}}),
    ("mapping $path with every option", ("inputs", 0, "mapping"), {"a": {"$path": "@.id", "$default": {"x": 1}, "$transforms": ["trim", "lower", "upper", "to_int", "to_float", "to_string", "hash_sha256", "mask"]}}),
    ("mapping $coalesce with every option", ("inputs", 0, "mapping"), {"a": {"$coalesce": ["$.a", "@.id"], "$default": 0, "$transforms": []}}),
    ("mapping $concat with every option", ("inputs", 0, "mapping"), {"a": {"$concat": ["$.a", "-", 1, None], "$separator": "", "$transforms": ["upper"]}}),
]

# Rules that JSON Schema cannot express: only the loader rejects them.
SEMANTIC_REJECTS: list[tuple[str, tuple[Any, ...], Any]] = [
    ("pause order", ("resilience",), {"initial_pause_seconds": 10, "max_pause_seconds": 5}),
    ("destination timeout not below visibility", ("destination", "timeout_seconds"), 30),
    ("destination timeout not below input visibility", ("inputs", 0, "visibility_timeout_seconds"), 5),
    ("lease below visibility", ("idempotency", "lease_seconds"), 10),
    ("lease below input visibility", ("inputs", 0, "visibility_timeout_seconds"), 120),
    ("input topic equals output topic", ("inputs", 0, "topic"), "analyses.decided"),
    ("url port out of range", ("destination", "url"), "http://host:99999/x"),
    ("url port not numeric", ("transport", "url"), "http://host:port"),
    ("url with broken ipv6 literal", ("idempotency", "url"), "http://[::1/x"),
    ("regex with nested quantifier", ("inputs", 0, "when"), {"path": "$.a", "regex": "^(a+)+$"}),
    ("regex with quantified alternation", ("inputs", 0, "when"), {"path": "$.a", "regex": "(a|aa)*b"}),
    ("regex with backreference", ("inputs", 0, "when"), {"path": "$.a", "regex": r"(a)\1"}),
    ("regex that does not compile", ("inputs", 0, "when"), {"path": "$.a", "regex": "(["}),
    ("regex with two unbounded quantifiers", ("inputs", 0, "when"), {"path": "$.a", "regex": "a*a*c"}),
    ("regex with three unbounded quantifiers", ("inputs", 0, "when"), {"path": "$.a", "regex": "a*a*a*c"}),
    ("regex with unbounded groups in sequence", ("inputs", 0, "when"), {"path": "$.a", "regex": "(.*)(.*)x"}),
    ("regex with two anchored unbounded quantifiers", ("inputs", 0, "when"), {"path": "$.a", "regex": "^a*a*c"}),
    ("regex with an unanchored unbounded quantifier", ("inputs", 0, "when"), {"path": "$.a", "regex": "a*c"}),
    ("regex with a long tail after the quantifier", ("inputs", 0, "when"), {"path": "$.a", "regex": "a*" + "a" * 250 + "c"}),
    ("regex with many optional atoms", ("inputs", 0, "when"), {"path": "$.a", "regex": "a?" * 14 + "c"}),
    ("regex with a comment", ("inputs", 0, "when"), {"path": "$.a", "regex": "(?#[)a*(?#])"}),
    ("mapping nested deeper than 16 levels", ("inputs", 0, "mapping"), nested_mapping(17)),
]


class TestLoaderAndSchemaAgree(unittest.TestCase):
    def test_base_config_is_accepted_by_both(self) -> None:
        self.assertTrue(is_valid(base_config(), SCHEMA))
        self.assertTrue(loader_accepts(base_config()))

    def test_hostile_inputs_are_rejected_by_loader_and_schema(self) -> None:
        for label, path, value in STRUCTURAL_REJECTS:
            with self.subTest(label):
                config = with_value(path, value)
                self.assertFalse(loader_accepts(config), "loader accepted")
                self.assertFalse(is_valid(config, SCHEMA), "schema accepted")

    def test_valid_variants_are_accepted_by_loader_and_schema(self) -> None:
        for label, path, value in STRUCTURAL_ACCEPTS:
            with self.subTest(label):
                config = with_value(path, value)
                self.assertTrue(is_valid(config, SCHEMA), "schema rejected")
                self.assertTrue(loader_accepts(config), "loader rejected")

    def test_cross_field_rules_are_enforced_by_the_loader(self) -> None:
        for label, path, value in SEMANTIC_REJECTS:
            with self.subTest(label):
                self.assertFalse(loader_accepts(with_value(path, value)))

    def test_root_must_be_an_object_for_both(self) -> None:
        for root in ([], "config", None, 1):
            with self.subTest(root=root):
                self.assertFalse(loader_accepts(root))
                self.assertFalse(is_valid(root, SCHEMA))

    def test_shipped_example_is_accepted_by_both(self) -> None:
        example = json.loads((BLOCK_DIR / "examples" / "minimal.config.json").read_text(encoding="utf-8"))
        self.assertTrue(is_valid(example, SCHEMA))
        self.assertTrue(loader_accepts(example))

    def test_every_nested_object_schema_is_closed(self) -> None:
        open_objects = [
            name
            for name in ("transport", "polling", "resilience", "destination", "output")
            if SCHEMA["properties"][name].get("additionalProperties") is not False
        ]
        self.assertEqual(open_objects, [])
        self.assertIs(SCHEMA["properties"]["inputs"]["items"]["additionalProperties"], False)
        self.assertIs(SCHEMA["$defs"]["idempotency"]["additionalProperties"], False)


class TestLoaderNeverLeaksOtherErrors(unittest.TestCase):
    def test_deeply_nested_file_is_a_configuration_error(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "deep.json"
            path.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                load_config(path, {})

    def test_deeply_nested_when_and_mapping_are_configuration_errors(self) -> None:
        when: dict[str, Any] = {"path": "$.a", "eq": 1}
        mapping: dict[str, Any] = {"a": "$.a"}
        for _ in range(5000):
            when = {"not": when}
            mapping = {"a": mapping}
        for path, value in ((("inputs", 0, "when"), when), (("inputs", 0, "mapping"), mapping)):
            with self.subTest(path=path):
                with self.assertRaises(ConfigurationError):
                    validate_config(with_value(path, value), {})

    def test_environment_overrides_are_validated(self) -> None:
        hostile = (
            {"TRANSPORT_URL": "http://host:99999"},
            {"TRANSPORT_URL": "http://[::1"},
            {"INGESTION_TRANSPORT_BACKEND": "kafka"},
            {"AWS_REGION": "us east"},
            {"AWS_ENDPOINT_URL": "localhost:4566"},
        )
        for env in hostile:
            with self.subTest(env=env):
                with self.assertRaises(ConfigurationError):
                    validate_config(base_config(), env)

    def test_port_accepts_only_ascii_digits_in_range(self) -> None:
        self.assertEqual(parse_port("0"), 0)
        self.assertEqual(parse_port("65535"), 65535)
        for raw in ("65536", "-1", "", "80.0", "\u00b2", "\u0661\u0662", " 80", "9" * 5000):
            with self.subTest(raw=raw):
                with self.assertRaises(ConfigurationError):
                    parse_port(raw)


class TestRegexSafety(unittest.TestCase):
    def test_safe_patterns_are_accepted(self) -> None:
        safe = (
            "^[a-z]+-[0-9]{2}$",
            "abc",
            r"\d{1,9}\.\d{1,9}",
            "(?:ab)c{1,9}",
            r"^[(+*)]+x",
            r"^a\(b\)+",
            "(GET|POST|PUT|PATCH|DELETE)",
            r"^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$",
            "^https?://[a-z0-9.-]{1,60}/orders/",
            "order-[0-9]{1,6}",
            "^order-.*",
            r"\Aorder-.*",
            "^a{,}b",
            "x{2}y{",
            "[]*+?{1,9}]",
            "(?i)order-[a-z]{1,8}",
            "(?i)^a*c",
            "(a){9}",
            r"(\.[0-9]{1,3}){3}",
        )
        for pattern in safe:
            with self.subTest(pattern=pattern):
                self.assertTrue(is_safe_regex(pattern))

    def test_nested_quantifiers_and_backreferences_are_rejected(self) -> None:
        dangerous = (
            "^(a+)+",
            "^(a*)*b",
            "(a|aa)+",
            "^((ab)+c)*",
            "^(a+){2,}",
            "^(?:a+)?",
            "^(a?){1,9}",
            r"^(\.[0-9]{1,3}){1,3}",
            r"(a)\1",
            "(?P<n>a)(?P=n)",
            "a" * 257,
            "([",
        )
        for pattern in dangerous:
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_patterns_that_backtrack_polynomially_are_rejected(self) -> None:
        dangerous = (
            "a*a*c",
            "a*a*a*c",
            "a*a*a*a*a*c",
            "(.*)(.*)x",
            "(.*)(.*)(.*)(.*)x",
            ".*=.*=.*;",
            r"\d+\.\d+",
            r"^\d+\.\d{1,9}$",
            "^a*" + "a?" * 8 + "c",
            "^(ab)*" + "ab" * 100 + "c",
            "^a*a*c",
            "^(.*)(.*)x",
            "^a+?a+?c",
            "^a*+a*c",
            "^a{1,}a{2,}c",
            "^a{,}a{,}c",
            "^a{0,2000}a{0,2000}c",
            "a{0,250}a{0,250}c",
            "^(?=.*a).*b",
            "a*" + "a" * 250 + "c",
            "a*" + "[a-z]{80}" * 20 + "c",
            "a*" + "(?:aaaaaaaaaaaaaaaaaaaa){150}" + "c",
            "a*" + "(?=a)" * 50 + "c",
        )
        for pattern in dangerous:
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_unbounded_quantifier_needs_a_pattern_anchored_at_the_start(self) -> None:
        for pattern in ("a*c", "order-.*", "[a-z]+-[0-9]{2}$", "(?m)^a*c", "(?im)^a*c", "^a*c|b*d", "b|^a*c", "(^a*c)"):
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_patterns_that_backtrack_exponentially_without_a_star_are_rejected(self) -> None:
        dangerous = ("a?" * 14 + "c", "(?:a|a)" * 14 + "c", "a?" * 10 + "a" * 230 + "c", "(a|ab|c|d)" * 8, "^" + "a?" * 24 + "c")
        for pattern in dangerous:
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_constructs_that_hide_quantifiers_from_the_check_are_rejected(self) -> None:
        for pattern in ("(?#[)a*a*a*c(?#])", "^(?#[)a*a*a*c(?#])", "(?x)a # [\n * a*c # ]", "(?ix) a", "(?x: a )", "(?i-x:a)"):
            with self.subTest(pattern=pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_worst_accepted_shapes_stay_fast_on_the_longest_value(self) -> None:
        longest = "a" * MAX_REGEX_INPUT_LENGTH
        pairs = "ab" * (MAX_REGEX_INPUT_LENGTH // 2)
        worst = (
            ("^a*c", longest),
            ("^a*" + "a" * 50 + "c", longest),
            ("^a*?" + r"\B" * 120 + "-", longest),
            ("^[ab]*" + "ab" * 25 + "c", pairs),
            ("^" + "a?" * 18 + "a" * 10 + "c", longest),
            ("^" + "(?:a|a)" * 17 + "c", longest),
            ("a?" * 8 + "aaaaaaac", longest),
            ("(?:a|a)" * 7 + "c", longest),
            ("[a-z]{80}" * 20 + "c", longest),
            ("(?:ab){1000}c", pairs),
        )
        for pattern, value in worst:
            with self.subTest(pattern=pattern):
                self.assertTrue(is_safe_regex(pattern))
                started = time.monotonic()
                self.assertFalse(matches_specification({"path": "$.v", "regex": pattern}, {"data": {"v": value}}))
                self.assertLess(time.monotonic() - started, 1.0)

    def test_long_values_do_not_match_and_return_fast(self) -> None:
        spec = {"path": "$.a", "regex": "a"}
        self.assertTrue(matches_specification(spec, {"data": {"a": "a" * 4096}}))
        started = time.monotonic()
        self.assertFalse(matches_specification(spec, {"data": {"a": "a" * 4097}}))
        self.assertLess(time.monotonic() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
