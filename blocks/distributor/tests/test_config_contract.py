"""Loader strictness (D7), regex safety (D8) and loader/schema parity for the distributor configuration."""

from __future__ import annotations

import copy
import itertools
import json
import time
import unittest
from pathlib import Path
from typing import Any

from distributor.config.loader import ConfigurationError, validate_config
from distributor.domain.projection import matches_specification
from distributor.domain.regex_safety import is_safe_regex
from tests.json_schema import is_valid

BLOCK_DIR = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((BLOCK_DIR / "contracts" / "config.schema.json").read_text(encoding="utf-8"))


def base_config() -> dict[str, Any]:
    return {
        "subscription": "distributor-test",
        "source": {"topic": "orders.decided"},
        "targets": [
            {
                "name": "accounting",
                "topic": "accounting.entries",
                "event_type": "example.accounting.entry.v1",
                "mapping": {"reference": "$.order_id"},
            }
        ],
    }


def changed(path: list[Any], value: Any) -> dict[str, Any]:
    """Returns the base config with `value` stored at `path`, creating intermediate objects."""
    config = base_config()
    node: Any = config
    for key in path[:-1]:
        if isinstance(node, dict) and key not in node:
            node[key] = {}
        node = node[key]
    node[path[-1]] = value
    return config


def without(path: list[Any]) -> dict[str, Any]:
    config = base_config()
    node: Any = config
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    return config


def template_target(**extra: Any) -> dict[str, Any]:
    config = without(["targets", 0, "topic"])
    config["targets"][0].update({"topic_template": "notify.{{$.channel}}", "allowed_topics": ["notify.email"]})
    config["targets"][0].update(extra)
    return config


def loader_accepts(config: Any) -> bool:
    try:
        validate_config(copy.deepcopy(config), {})
    except ConfigurationError:
        return False
    return True


T0 = ["targets", 0]
ACCEPTED: dict[str, Any] = {
    "base": base_config(),
    "sources list": {**without(["source"]), "sources": [{"topic": "a.b"}, {"topic": "c.d"}]},
    "integral float": changed(["transport", "max_deliveries"], 5.0),
    "aws endpoint null": changed(["transport", "aws_endpoint_url"], None),
    "aws endpoint url": changed(["transport", "aws_endpoint_url"], "http://127.0.0.1:4566"),
    "string maps": changed(["transport", "queue_urls"], {"orders.decided": "http://queue"}),
    "wait zero": changed(["polling", "wait_seconds"], 0),
    "recovery flag": changed(["resilience", "single_read_on_recovery"], False),
    "template target": template_target(),
    "template with spaces": template_target(topic_template="notify.{{ @.subject }}"),
    "when null": changed(T0 + ["when"], None),
    "when regex": changed(T0 + ["when"], {"path": "$.channel", "regex": "^[a-z]{1,32}-[0-9]{1,3}$"}),
    "when nested": changed(T0 + ["when"], {"all": [{"not": {"path": "$.a", "exists": True}}, {"any": [{"path": "@.type", "in": ["x"]}]}]}),
    "mapping leaves": changed(
        T0 + ["mapping"],
        {
            "a": {"$const": {"any": [1]}},
            "b": {"$path": "$.b", "$default": None, "$transforms": ["trim", "lower"]},
            "c": {"$coalesce": ["$.c", "@.subject"], "$default": 0},
            "d": {"$concat": ["$.a", "-", 3], "$separator": "/"},
            "nested": {"deep": {"leaf": "@.time"}},
        },
    ),
}

REJECTED: dict[str, Any] = {
    "not an object": [],
    "unknown root key": changed(["extra"], 1),
    "subscription missing": without(["subscription"]),
    "subscription format": changed(["subscription"], "Bad Name"),
    "subscription trailing newline": changed(["subscription"], "name\n"),
    "transport not object": changed(["transport"], []),
    "transport unknown key": changed(["transport", "retries"], 3),
    "backend unknown": changed(["transport", "backend"], "kafka"),
    "backend unhashable": changed(["transport", "backend"], ["http"]),
    "url not string": changed(["transport", "url"], 8090),
    "url scheme": changed(["transport", "url"], "ftp://host"),
    "url without host": changed(["transport", "url"], "http://"),
    "url with space": changed(["transport", "url"], "http://host/a b"),
    "max_deliveries bool": changed(["transport", "max_deliveries"], True),
    "max_deliveries fraction": changed(["transport", "max_deliveries"], 2.5),
    "max_deliveries zero": changed(["transport", "max_deliveries"], 0),
    "max_deliveries overflow": changed(["transport", "max_deliveries"], 10**400),
    "visibility infinite": changed(["transport", "visibility_timeout_seconds"], float("inf")),
    "visibility string": changed(["transport", "visibility_timeout_seconds"], "30"),
    "aws_region not string": changed(["transport", "aws_region"], 1),
    "aws_region empty": changed(["transport", "aws_region"], ""),
    "aws endpoint not url": changed(["transport", "aws_endpoint_url"], "localhost:4566"),
    "aws endpoint number": changed(["transport", "aws_endpoint_url"], 4566),
    "local_emulator int": changed(["transport", "local_emulator"], 1),
    "queue_urls list": changed(["transport", "queue_urls"], ["x"]),
    "queue_urls empty value": changed(["transport", "queue_urls"], {"orders.decided": ""}),
    "dlq_urls number value": changed(["transport", "dlq_urls"], {"orders.decided": 1}),
    "polling unknown key": changed(["polling", "interval"], 1),
    "max_messages bool": changed(["polling", "max_messages"], False),
    "max_messages too large": changed(["polling", "max_messages"], 101),
    "wait negative": changed(["polling", "wait_seconds"], -1),
    "wait nan": changed(["polling", "wait_seconds"], float("nan")),
    "resilience unknown key": changed(["resilience", "jitter"], True),
    "backoff unknown": changed(["resilience", "backoff_strategy"], "fibonacci"),
    "backoff unhashable": changed(["resilience", "backoff_strategy"], {}),
    "pause zero": changed(["resilience", "initial_pause_seconds"], 0),
    "recovery flag int": changed(["resilience", "single_read_on_recovery"], 0),
    "recovery flag string": changed(["resilience", "single_read_on_recovery"], "false"),
    "no source": without(["source"]),
    "source and sources": changed(["sources"], [{"topic": "a.b"}]),
    "source unknown key": changed(["source", "filter"], "x"),
    "source topic format": changed(["source", "topic"], "UPPER"),
    "source topic missing": changed(["source"], {}),
    "sources empty": {**without(["source"]), "sources": []},
    "sources item unknown key": {**without(["source"]), "sources": [{"topic": "a.b", "x": 1}]},
    "sources item not object": {**without(["source"]), "sources": ["a.b"]},
    "sources duplicated": {**without(["source"]), "sources": [{"topic": "a.b"}, {"topic": "a.b"}]},
    "targets missing": without(["targets"]),
    "targets empty": changed(["targets"], []),
    "target not object": changed(["targets"], ["x"]),
    "target unknown key": changed(T0 + ["priority"], 1),
    "target name format": changed(T0 + ["name"], "Accounting"),
    "target name missing": without(T0 + ["name"]),
    "event_type format": changed(T0 + ["event_type"], "entry"),
    "topic null": changed(T0 + ["topic"], None),
    "topic empty": changed(T0 + ["topic"], ""),
    "topic format": changed(T0 + ["topic"], "Bad Topic"),
    "no topic at all": without(T0 + ["topic"]),
    "topic and template": changed(T0 + ["topic_template"], "notify.{{$.channel}}"),
    "topic and template with allowed": template_target(topic="accounting.entries"),
    "allowed_topics with fixed topic": changed(T0 + ["allowed_topics"], ["accounting.entries"]),
    "template without allowed": template_target(allowed_topics=[]),
    "template missing allowed": {**base_config(), "targets": [{k: v for k, v in template_target()["targets"][0].items() if k != "allowed_topics"}]},
    "template not string": template_target(topic_template=["notify"]),
    "template empty": template_target(topic_template=""),
    "template bad path": template_target(topic_template="notify.{{channel}}"),
    "template unbalanced": template_target(topic_template="notify.{{$.channel"),
    "template uppercase literal": template_target(topic_template="Notify.{{$.channel}}"),
    "allowed_topics string": template_target(allowed_topics="notify.email"),
    "allowed_topics number item": template_target(allowed_topics=[1]),
    "allowed_topics bad format": template_target(allowed_topics=["Notify Email"]),
    "on_no_subscriber unknown": changed(T0 + ["on_no_subscriber"], "drop"),
    "on_no_subscriber unhashable": changed(T0 + ["on_no_subscriber"], []),
    "on_missing_field unknown": changed(T0 + ["on_missing_field"], "ignore"),
    "on_missing_field unhashable": changed(T0 + ["on_missing_field"], {}),
    "when empty": changed(T0 + ["when"], {}),
    "when list": changed(T0 + ["when"], []),
    "when unknown operator": changed(T0 + ["when"], {"path": "$.a", "like": "x"}),
    "when two operators": changed(T0 + ["when"], {"path": "$.a", "eq": 1, "neq": 2}),
    "when without operator": changed(T0 + ["when"], {"path": "$.a"}),
    "when bad path": changed(T0 + ["when"], {"path": "a.b", "eq": 1}),
    "when all empty": changed(T0 + ["when"], {"all": []}),
    "when all with extra key": changed(T0 + ["when"], {"all": [{"path": "$.a", "eq": 1}], "path": "$.a"}),
    "when in not list": changed(T0 + ["when"], {"path": "$.a", "in": "x"}),
    "when exists not bool": changed(T0 + ["when"], {"path": "$.a", "exists": 1}),
    "when gt bool": changed(T0 + ["when"], {"path": "$.a", "gt": True}),
    "when gt string": changed(T0 + ["when"], {"path": "$.a", "gt": "1"}),
    "when regex not string": changed(T0 + ["when"], {"path": "$.a", "regex": 1}),
    "when regex too long": changed(T0 + ["when"], {"path": "$.a", "regex": "a" * 257}),
    "when all with null": changed(T0 + ["when"], {"all": [None]}),
    "when any with null": changed(T0 + ["when"], {"any": [{"path": "$.a", "eq": 1}, None]}),
    "when not null": changed(T0 + ["when"], {"not": None}),
    "when nested invalid": changed(T0 + ["when"], {"not": {"any": [{"path": "$.a", "eq": 1}, {}]}}),
    "mapping missing": without(T0 + ["mapping"]),
    "mapping empty": changed(T0 + ["mapping"], {}),
    "mapping list": changed(T0 + ["mapping"], ["$.a"]),
    "mapping field name": changed(T0 + ["mapping"], {"bad field": "$.a"}),
    "mapping bad path": changed(T0 + ["mapping"], {"a": "order_id"}),
    "mapping number": changed(T0 + ["mapping"], {"a": 1}),
    "mapping unknown directive": changed(T0 + ["mapping"], {"a": {"$eval": "1"}}),
    "mapping const with extra": changed(T0 + ["mapping"], {"a": {"$const": 1, "$default": 2}}),
    "mapping path with extra": changed(T0 + ["mapping"], {"a": {"$path": "$.a", "$separator": "-"}}),
    "mapping unknown transform": changed(T0 + ["mapping"], {"a": {"$path": "$.a", "$transforms": ["rot13"]}}),
    "mapping transforms not list": changed(T0 + ["mapping"], {"a": {"$path": "$.a", "$transforms": "trim"}}),
    "mapping coalesce empty": changed(T0 + ["mapping"], {"a": {"$coalesce": []}}),
    "mapping coalesce bad path": changed(T0 + ["mapping"], {"a": {"$coalesce": ["x"]}}),
    "mapping concat empty": changed(T0 + ["mapping"], {"a": {"$concat": []}}),
    "mapping separator not string": changed(T0 + ["mapping"], {"a": {"$concat": ["$.a"], "$separator": 1}}),
    "mapping nested empty": changed(T0 + ["mapping"], {"a": {}}),
    "mapping nested mixed": changed(T0 + ["mapping"], {"a": {"b": "$.b", "$path": "$.a"}}),
}


class TestLoaderAndSchemaAgree(unittest.TestCase):
    def test_schema_and_loader_accept_the_same_valid_inputs(self) -> None:
        for name, config in ACCEPTED.items():
            with self.subTest(name):
                self.assertTrue(is_valid(config, SCHEMA), "schema rejects")
                self.assertTrue(loader_accepts(config), "loader rejects")

    def test_schema_and_loader_reject_the_same_hostile_inputs(self) -> None:
        for name, config in REJECTED.items():
            with self.subTest(name):
                self.assertFalse(is_valid(config, SCHEMA), "schema accepts")
                self.assertFalse(loader_accepts(config), "loader accepts")

    def test_shipped_examples_are_valid_for_both(self) -> None:
        examples = sorted((BLOCK_DIR / "examples").glob("*.json"))
        self.assertTrue(examples)
        for path in examples:
            with self.subTest(path.name):
                config = json.loads(path.read_text(encoding="utf-8"))
                self.assertTrue(is_valid(config, SCHEMA))
                self.assertTrue(loader_accepts(config))

    def test_every_nested_object_schema_is_closed(self) -> None:
        open_objects = [where for where, node in _object_schemas(SCHEMA, "#") if "additionalProperties" not in node]
        self.assertEqual(open_objects, [])


def _object_schemas(node: Any, where: str):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield where, node
        for key, item in node.items():
            yield from _object_schemas(item, f"{where}/{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _object_schemas(item, f"{where}/{index}")


class TestLoaderOnlyRules(unittest.TestCase):
    """Cross-field rules a JSON Schema cannot express."""

    def assert_rejected(self, config: Any, fragment: str, env: dict[str, str] | None = None) -> None:
        with self.assertRaises(ConfigurationError) as caught:
            validate_config(config, env or {})
        self.assertIn(fragment, str(caught.exception))

    def test_allowed_topic_cannot_loop_back_to_a_source(self) -> None:
        self.assert_rejected(template_target(allowed_topics=["notify.email", "orders.decided"]), "source topic")

    def test_fixed_topic_cannot_loop_back_to_a_source(self) -> None:
        self.assert_rejected(changed(T0 + ["topic"], "orders.decided"), "source topic")

    def test_duplicate_target_names_are_rejected(self) -> None:
        config = base_config()
        config["targets"].append(copy.deepcopy(config["targets"][0]))
        self.assert_rejected(config, "duplicate target name")

    def test_initial_pause_cannot_exceed_the_maximum(self) -> None:
        config = changed(["resilience", "initial_pause_seconds"], 10)
        config["resilience"]["max_pause_seconds"] = 5
        self.assert_rejected(config, "max_pause_seconds")

    def test_malformed_ipv6_url_is_a_configuration_error(self) -> None:
        self.assert_rejected(changed(["transport", "url"], "http://[::1"), "transport.url")

    def test_environment_overrides_are_validated_too(self) -> None:
        self.assert_rejected(base_config(), "transport.backend", {"DISTRIBUTOR_TRANSPORT_BACKEND": "kafka"})
        self.assert_rejected(base_config(), "transport.url", {"TRANSPORT_URL": "not a url"})
        self.assert_rejected(base_config(), "transport.aws_endpoint_url", {"AWS_ENDPOINT_URL": "nope"})

    def test_unsafe_regex_in_when_is_rejected(self) -> None:
        for pattern in ("(a+)+$", "(a|aa)*b", "(a*)*", "([a-z]+){2,}", r"(a)\1", "(?P<x>a)(?P=x)", "((a+)b)*", "("):
            with self.subTest(pattern):
                self.assert_rejected(changed(T0 + ["when"], {"path": "$.a", "regex": pattern}), "when")

    def test_loader_returns_normalized_values(self) -> None:
        loaded = validate_config(template_target(), {})
        target = loaded["targets"][0]
        self.assertIsNone(target["topic"])
        self.assertEqual(target["allowed_topics"], ["notify.email"])
        self.assertIs(loaded["resilience"]["single_read_on_recovery"], True)
        self.assertEqual(loaded["transport"]["max_deliveries"], 5)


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
)
REPEATED_PIECES = ("a*", "[ab]+", r"\d{2,}", ".*?", "(?:ab)+", "x", r"\d{4}", "[*+]")
UNBOUNDED_PIECES = REPEATED_PIECES[:5]


class TestRegexSafety(unittest.TestCase):
    def test_ordinary_patterns_are_safe(self) -> None:
        ordinary = (
            "^[a-z]{1,32}-[0-9]{1,3}$", r"^\d{4}-\d{2}$", "(?:abc|def)", "(abc){1}", r"^a\(b{1,40}\)c", "^[(+*]{1,40}x", "(?i)channel-[ab]",
            "^[a-z]{1,32}[0-9]{1,12}$", r"\Aorder-\d{1,12}-\w{1,32}", "^(red|green|blue)$", r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$", "colou?r", "a{",
            "x{2}?y",
        )
        for pattern in ordinary:
            with self.subTest(pattern):
                self.assertTrue(is_safe_regex(pattern))

    def test_unbounded_or_group_repetitions_once_accepted_are_now_over_the_cost_model(self) -> None:
        once_accepted = ("^[a-z]+-[0-9]{1,3}$", "(abc)+", r"^a\(b+\)*c", "[(+*]+x", "^[a-z]+[0-9]+$", r"\Aorder-\d+-\w+", r"^a\(b+\)c", "^[(+*]+x")
        for pattern in once_accepted:
            with self.subTest(pattern):
                self.assertFalse(is_safe_regex(pattern))

    def test_patterns_that_backtrack_polynomially_are_rejected_by_the_loader(self) -> None:
        for pattern in POLYNOMIAL_PATTERNS:
            with self.subTest(pattern[:30]):
                self.assertFalse(is_safe_regex(pattern))
                self.assertFalse(loader_accepts(changed(T0 + ["when"], {"path": "$.a", "regex": pattern})))

    def test_no_accepted_pattern_has_an_unbounded_quantifier(self) -> None:
        accepted = 0
        for anchor in ("", "^"):
            for pieces in itertools.product(REPEATED_PIECES, repeat=3):
                pattern = anchor + "".join(pieces)
                if not is_safe_regex(pattern):
                    continue
                accepted += 1
                unbounded = sum(piece in UNBOUNDED_PIECES for piece in pieces)
                with self.subTest(pattern):
                    self.assertEqual(unbounded, 0)
        self.assertGreater(accepted, 50)

    def test_costliest_accepted_patterns_stay_fast_on_the_largest_value(self) -> None:
        cases = (("^.{0,400}=x", "a"), (r"^\s{0,400}$x", " "), ("^a{0,999}a{900}b", "a"), ("a{0,6}a?a?b", "a"), ("^[ab]{1,1000}c", "a"), ("(?:ab){160}c", "ab"))
        for pattern, unit in cases:
            with self.subTest(pattern):
                self.assertTrue(is_safe_regex(pattern))
                text = (unit * 4096)[:4096]
                started = time.monotonic()
                self.assertFalse(matches_specification({"path": "$.text", "regex": pattern}, {"data": {"text": text}}))
                self.assertLess(time.monotonic() - started, 5.0)

    def test_long_values_never_match_and_never_run_the_engine(self) -> None:
        spec = {"path": "$.text", "regex": "a"}
        self.assertTrue(matches_specification(spec, {"data": {"text": "a" * 4096}}))
        self.assertFalse(matches_specification(spec, {"data": {"text": "a" * 4097}}))

    def test_accepted_pattern_is_fast_on_a_hostile_value(self) -> None:
        spec = {"path": "$.text", "regex": "^[a-z]{1,1000}$"}
        self.assertTrue(is_safe_regex(spec["regex"]))
        started = time.monotonic()
        self.assertFalse(matches_specification(spec, {"data": {"text": "a" * 4095 + "!"}}))
        self.assertLess(time.monotonic() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
