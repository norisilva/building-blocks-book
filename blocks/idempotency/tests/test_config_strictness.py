"""Hostile configuration matrix: the loader and the published schema must agree."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from idempotency.config.loader import ConfigurationError, load_config, validate_config
from idempotency.config.regex_safety import UnsafePatternError, ensure_safe_pattern
from idempotency.domain.errors import InvalidKeyError
from idempotency.domain.policies import KeyPolicy
from tests.schema_validator import schema_errors

BLOCK_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((BLOCK_ROOT / "contracts" / "config.schema.json").read_text(encoding="utf-8"))

# Cases the JSON Schema can express: both verdicts must be identical.
STRUCTURAL_CASES: list[tuple[str, object, bool]] = [
    ("empty object", {}, True),
    ("root is a list", [], False),
    ("root is a string", "storage", False),
    ("unknown root key", {"extra": 1}, False),
    ("section is a list", {"storage": []}, False),
    ("section is null", {"http": None}, False),
    ("unknown key in storage", {"storage": {"sqlite_file": "a.sqlite"}}, False),
    ("unknown key in key_policy", {"key_policy": {"regex": "a"}}, False),
    ("unknown key in ttl_policy", {"ttl_policy": {"lease": 1}}, False),
    ("unknown key in http", {"http": {"hostname": "x"}}, False),
    ("unknown key in observability", {"observability": {"level": "debug"}}, False),
    ("backend not in enum", {"storage": {"backend": "redis"}}, False),
    ("backend as boolean", {"storage": {"backend": True}}, False),
    ("backend as list", {"storage": {"backend": ["sqlite"]}}, False),
    ("sqlite filename ok", {"storage": {"sqlite_filename": "my-keys_2.sqlite"}}, True),
    ("sqlite filename escapes upward", {"storage": {"sqlite_filename": "../../outside.sqlite"}}, False),
    ("sqlite filename absolute posix", {"storage": {"sqlite_filename": "/etc/keys.sqlite"}}, False),
    ("sqlite filename absolute windows", {"storage": {"sqlite_filename": "C:\\keys.sqlite"}}, False),
    ("sqlite filename dot dot", {"storage": {"sqlite_filename": ".."}}, False),
    ("sqlite filename trailing newline", {"storage": {"sqlite_filename": "keys.sqlite\n"}}, False),
    ("sqlite filename empty", {"storage": {"sqlite_filename": ""}}, False),
    ("sqlite filename number", {"storage": {"sqlite_filename": 7}}, False),
    ("sqlite timeout boolean", {"storage": {"sqlite_timeout_seconds": True}}, False),
    ("sqlite timeout string", {"storage": {"sqlite_timeout_seconds": "1"}}, False),
    ("sqlite timeout overflow", {"storage": {"sqlite_timeout_seconds": 10**400}}, False),
    ("sqlite timeout infinity", {"storage": {"sqlite_timeout_seconds": float("inf")}}, False),
    ("sqlite timeout nan", {"storage": {"sqlite_timeout_seconds": float("nan")}}, False),
    ("table name as number", {"storage": {"dynamodb_table_name": 5}}, False),
    ("table name with spaces", {"storage": {"dynamodb_table_name": "my table"}}, False),
    ("table name ok", {"storage": {"dynamodb_table_name": "keys-table"}}, True),
    ("table name null", {"storage": {"dynamodb_table_name": None}}, False),
    ("dynamodb without table", {"storage": {"backend": "dynamodb"}}, False),
    ("dynamodb with null table", {"storage": {"backend": "dynamodb", "dynamodb_table_name": None}}, False),
    ("dynamodb with table", {"storage": {"backend": "dynamodb", "dynamodb_table_name": "keys-table"}}, True),
    ("sqlite without table", {"storage": {"backend": "sqlite"}}, True),
    ("region as number", {"storage": {"dynamodb_region": 1}}, False),
    ("region with slash", {"storage": {"dynamodb_region": "us/east"}}, False),
    ("endpoint null", {"storage": {"dynamodb_endpoint_url": None}}, True),
    ("endpoint ok", {"storage": {"dynamodb_endpoint_url": "http://127.0.0.1:4566"}}, True),
    ("endpoint as number", {"storage": {"dynamodb_endpoint_url": 4566}}, False),
    ("endpoint without scheme", {"storage": {"dynamodb_endpoint_url": "localhost:4566"}}, False),
    ("endpoint file scheme", {"storage": {"dynamodb_endpoint_url": "file:///etc/passwd"}}, False),
    ("hash key empty", {"storage": {"dynamodb_hash_key_name": ""}}, False),
    ("hash key with space", {"storage": {"dynamodb_hash_key_name": "my key"}}, False),
    ("ttl attribute as boolean", {"storage": {"dynamodb_ttl_attribute_name": False}}, False),
    ("local emulator as integer", {"storage": {"local_emulator": 1}}, False),
    ("local emulator as string", {"storage": {"local_emulator": "true"}}, False),
    ("local emulator off", {"storage": {"local_emulator": False}}, True),
    ("local emulator without endpoint", {"storage": {"local_emulator": True}}, False),
    ("local emulator with null endpoint", {"storage": {"local_emulator": True, "dynamodb_endpoint_url": None}}, False),
    (
        "local emulator with endpoint",
        {"storage": {"local_emulator": True, "dynamodb_endpoint_url": "http://127.0.0.1:4566"}},
        True,
    ),
    ("pattern as number", {"key_policy": {"pattern": 1}}, False),
    ("pattern empty", {"key_policy": {"pattern": ""}}, False),
    ("pattern too long", {"key_policy": {"pattern": "^" + "a" * 256 + "$"}}, False),
    ("max_length boolean", {"key_policy": {"max_length": True}}, False),
    ("max_length fractional", {"key_policy": {"max_length": 10.5}}, False),
    ("max_length integral float", {"key_policy": {"max_length": 10.0}}, True),
    ("max_length zero", {"key_policy": {"max_length": 0}}, False),
    ("max_length above ceiling", {"key_policy": {"max_length": 1025}}, False),
    ("max_length overflow", {"key_policy": {"max_length": 10**400}}, False),
    ("prefix as number", {"key_policy": {"namespace_prefix": 3}}, False),
    ("prefix too long", {"key_policy": {"namespace_prefix": "p" * 129}}, False),
    ("prefix with control char", {"key_policy": {"namespace_prefix": "a\nb"}}, False),
    ("lease boolean", {"ttl_policy": {"default_lease_seconds": True}}, False),
    ("lease string", {"ttl_policy": {"max_lease_seconds": "60"}}, False),
    ("retention overflow", {"ttl_policy": {"max_retention_seconds": 10**400}}, False),
    ("retention negative", {"ttl_policy": {"min_retention_seconds": -1}}, False),
    ("host as number", {"http": {"host": 1}}, False),
    ("host empty", {"http": {"host": ""}}, False),
    ("host with space", {"http": {"host": "local host"}}, False),
    ("port boolean", {"http": {"port": True}}, False),
    ("port as string", {"http": {"port": "8120"}}, False),
    ("port negative", {"http": {"port": -1}}, False),
    ("port above range", {"http": {"port": 65536}}, False),
    ("port zero", {"http": {"port": 0}}, True),
    ("body limit boolean", {"http": {"max_body_bytes": False}}, False),
    ("body limit too small", {"http": {"max_body_bytes": 1}}, False),
    ("request timeout list", {"http": {"request_timeout_seconds": [30]}}, False),
    ("hash algorithm md5", {"observability": {"key_hash_algorithm": "md5"}}, False),
    ("hash algorithm shake needs length", {"observability": {"key_hash_algorithm": "shake_128"}}, False),
    ("hash algorithm sha512", {"observability": {"key_hash_algorithm": "sha512"}}, True),
    ("hash algorithm blake2b", {"observability": {"key_hash_algorithm": "blake2b"}}, True),
    ("hash algorithm number", {"observability": {"key_hash_algorithm": 256}}, False),
]

# Rules JSON Schema cannot express (comparison between two fields, regex analysis): loader only.
SEMANTIC_REJECTIONS: list[tuple[str, dict]] = [
    ("nested quantifier", {"key_policy": {"pattern": "^(a+)+$"}}),
    ("quantified alternation", {"key_policy": {"pattern": "^(a|aa)*$"}}),
    ("backreference", {"key_policy": {"pattern": r"^(a)\1$"}}),
    ("invalid regex", {"key_policy": {"pattern": "^[a-z$"}}),
    ("default lease below minimum", {"ttl_policy": {"min_lease_seconds": 10, "default_lease_seconds": 5}}),
    ("minimum lease above maximum", {"ttl_policy": {"min_lease_seconds": 100, "max_lease_seconds": 50}}),
    ("default retention above maximum", {"ttl_policy": {"max_retention_seconds": 10, "default_retention_seconds": 20}}),
    ("verbose mode hides the outer quantifier", {"key_policy": {"pattern": "(?x)^(a+) +$"}}),
    ("comment hides the outer quantifier", {"key_policy": {"pattern": "^(a+)(?#c)+$"}}),
    ("adjacent unbounded quantifiers", {"key_policy": {"pattern": "^" + "a*" * 12 + "b$"}}),
    ("adjacent unbounded groups", {"key_policy": {"pattern": "^" + "(?:a*)" * 11 + "b$"}}),
    ("three unbounded quantifiers", {"key_policy": {"pattern": "^a*a*a*b$"}}),
    (
        "hash key equal to ttl attribute",
        {"storage": {"dynamodb_hash_key_name": "expires_at", "dynamodb_ttl_attribute_name": "expires_at"}},
    ),
]


def loader_accepts(raw: object) -> bool:
    try:
        validate_config(raw)  # type: ignore[arg-type]
    except ConfigurationError:
        return False
    return True


class TestLoaderAndSchemaAgree(unittest.TestCase):
    def test_structural_matrix_has_identical_verdicts(self) -> None:
        for name, raw, expected in STRUCTURAL_CASES:
            with self.subTest(case=name):
                self.assertEqual(loader_accepts(raw), expected, "loader verdict")
                self.assertEqual(schema_errors(raw, SCHEMA) == [], expected, "schema verdict")

    def test_semantic_rules_are_rejected_by_the_loader(self) -> None:
        for name, raw in SEMANTIC_REJECTIONS:
            with self.subTest(case=name):
                self.assertFalse(loader_accepts(raw))
                self.assertEqual(schema_errors(raw, SCHEMA), [], "the schema cannot express this rule")

    def test_the_schema_names_the_rules_only_the_loader_enforces(self) -> None:
        for section in ("storage", "key_policy", "ttl_policy"):
            with self.subTest(section=section):
                self.assertIn("Loader-only rule", SCHEMA["properties"][section]["description"])

    def test_every_schema_property_is_read_by_the_loader(self) -> None:
        for section, section_schema in SCHEMA["properties"].items():
            self.assertFalse(section_schema["additionalProperties"])
            for name in section_schema["properties"]:
                with self.subTest(field=f"{section}.{name}"):
                    with self.assertRaises(ConfigurationError):
                        validate_config({section: {name: {"hostile": []}}})

    def test_schema_defaults_equal_loader_defaults(self) -> None:
        config = validate_config({})
        for section, section_schema in SCHEMA["properties"].items():
            for name, prop in section_schema["properties"].items():
                if "default" in prop:
                    with self.subTest(field=f"{section}.{name}"):
                        self.assertEqual(getattr(getattr(config, section), name), prop["default"])


class TestLoaderNeverLeaksOtherExceptions(unittest.TestCase):
    def _load_text(self, text: str) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(text, encoding="utf-8")
            load_config(path, {})

    def test_deeply_nested_json_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            self._load_text("[" * 100_000 + "]" * 100_000)

    def test_huge_integer_literal_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            self._load_text('{"http": {"port": ' + "9" * 6000 + "}}")

    def test_infinity_literal_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            self._load_text('{"storage": {"sqlite_timeout_seconds": 1e400}}')

    def test_missing_file_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            load_config(BLOCK_ROOT / "does-not-exist.json", {})


class TestEnvironmentOverrides(unittest.TestCase):
    def test_port_must_use_ascii_digits(self) -> None:
        for hostile in ("\u00b2", "\uff18\uff11\uff12\uff10", "\u0668", "", " 80", "+80", "9" * 6000, "65536"):
            with self.subTest(port=hostile):
                with self.assertRaises(ConfigurationError):
                    validate_config({}, {"IDEMPOTENCY_PORT": hostile})
        self.assertEqual(validate_config({}, {"IDEMPOTENCY_PORT": "0"}).http.port, 0)

    def test_empty_or_malformed_host_is_rejected(self) -> None:
        for hostile in ("", " ", "a b", "host\r\nname"):
            with self.subTest(host=hostile):
                with self.assertRaises(ConfigurationError):
                    validate_config({}, {"IDEMPOTENCY_HOST": hostile})
        self.assertEqual(validate_config({}, {"IDEMPOTENCY_HOST": "::1"}).http.host, "::1")

    def test_environment_does_not_excuse_a_malformed_file_value(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config({"storage": {"dynamodb_table_name": None}}, {"IDEMPOTENCY_DYNAMODB_TABLE": "keys-table"})

    def test_environment_can_supply_what_the_file_leaves_out(self) -> None:
        env = {"IDEMPOTENCY_DYNAMODB_TABLE": "keys-table", "AWS_ENDPOINT_URL": "http://127.0.0.1:4566"}
        config = validate_config({"storage": {"backend": "dynamodb", "local_emulator": True}}, env)
        self.assertEqual(config.storage.dynamodb_table_name, "keys-table")

    def test_environment_values_obey_the_same_rules_as_the_file(self) -> None:
        hostile_envs = (
            {"IDEMPOTENCY_STORAGE_BACKEND": "redis"},
            {"IDEMPOTENCY_STORAGE_BACKEND": "dynamodb", "IDEMPOTENCY_DYNAMODB_TABLE": "bad table"},
            {"AWS_REGION": "us/east"},
            {"AWS_ENDPOINT_URL": "localhost:4566"},
            {"IDEMPOTENCY_DATA": ""},
        )
        for env in hostile_envs:
            with self.subTest(env=env):
                with self.assertRaises(ConfigurationError):
                    validate_config({}, env)


class TestKeyPatternSafety(unittest.TestCase):
    def test_safe_patterns_are_accepted(self) -> None:
        for pattern in (
            r"^[A-Za-z0-9._:-]+$",
            r"^[A-Za-z0-9._:-]{1,120}$",
            r"^order-[0-9]{4}-?[a-z]?$",
            r"^(?P<tenant>[a-z]{1,32}):[0-9]{1,18}$",
            r"^[(+*)]+\(\)$",
            r"^(?:ab){3}[a-z]{1,3}-[0-9]{1,5}$",
            r"^(?:sale|refund):[0-9]{1,18}$",
        ):
            with self.subTest(pattern=pattern):
                ensure_safe_pattern(pattern)

    def test_catastrophic_patterns_are_rejected(self) -> None:
        for pattern in (
            r"^(a+)+$",
            r"^(a*)*$",
            r"^(?:a+){2,}$",
            r"^(a|aa)+$",
            r"^((a+)?)*$",
            r"^(a)\1$",
            r"^(?P<x>a)(?P=x)$",
            "a" * 257,
            r"(?x)^(a+) +$",
            r"(?x)^ [a-z]+ : [0-9]+ $  # tenant and number",
            r"^(a+)(?#c)+$",
            "^" + "a*" * 12 + "b$",
            "^" + "(?:a*)" * 11 + "b$",
            "^" + "a?" * 30 + "b$",
            "^" + "(?:a|ab)" * 30 + "c$",
            "^" + "a{0,40}" * 6 + "b$",
            r"^(?:(?:a|ab)c?){3,}$",
            r"^(a)?(?(1)b|c)$",
        ):
            with self.subTest(pattern=pattern):
                with self.assertRaises(UnsafePatternError):
                    ensure_safe_pattern(pattern)

    def test_the_longest_accepted_backtracking_ends_quickly(self) -> None:
        config = validate_config({"key_policy": {"pattern": "^[a-z]*[0-9]$", "max_length": 1024}})
        policy = KeyPolicy(pattern=config.key_policy.pattern, max_length=config.key_policy.max_length)
        started = time.monotonic()
        with self.assertRaises(InvalidKeyError):
            policy.validate_and_qualify("a" * 1024)
        self.assertLess(time.monotonic() - started, 2.0)

    def test_the_input_length_bounds_what_a_pattern_may_cost(self) -> None:
        ensure_safe_pattern("^a*a*a*b$", max_input_length=20)
        with self.assertRaises(UnsafePatternError):
            ensure_safe_pattern("^a*a*a*b$", max_input_length=200)

    def test_max_length_alone_governs_length_with_the_default_pattern(self) -> None:
        config = validate_config({"key_policy": {"max_length": 500}})
        policy = KeyPolicy(pattern=config.key_policy.pattern, max_length=config.key_policy.max_length)
        self.assertEqual(policy.validate_and_qualify("k" * 500), "k" * 500)
        with self.assertRaises(InvalidKeyError):
            policy.validate_and_qualify("k" * 501)

    def test_key_with_trailing_newline_is_rejected(self) -> None:
        with self.assertRaises(InvalidKeyError):
            KeyPolicy().validate_and_qualify("order-1\n")


if __name__ == "__main__":
    unittest.main()
