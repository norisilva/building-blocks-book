"""The loader and contracts/config.schema.json must give the same verdict for hostile input."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from catalog.config.loader import ConfigurationError, load_config, validate_config
from tests.schema_validator import is_valid

BLOCK_ROOT = Path(__file__).resolve().parents[1]
CONFIG_SCHEMA = json.loads((BLOCK_ROOT / "contracts" / "config.schema.json").read_text(encoding="utf-8"))

ACCEPTED = True
REJECTED = False

HOSTILE_MATRIX = [
    ("empty config", {}, ACCEPTED),
    ("every section empty", {"search": {}, "reload": {}, "mcp": {}, "http": {}}, ACCEPTED),
    ("unknown root key", {"bad": True}, REJECTED),
    ("roots not a list", {"roots": "blocks"}, REJECTED),
    ("roots empty", {"roots": []}, REJECTED),
    ("roots with empty path", {"roots": [""]}, REJECTED),
    ("roots with number", {"roots": [1]}, REJECTED),
    ("roots with NUL byte", {"roots": ["a\x00b"]}, REJECTED),
    ("search not an object", {"search": []}, REJECTED),
    ("search unknown key", {"search": {"fuzzy": True}}, REJECTED),
    ("strategy unknown", {"search": {"strategy": "bm25"}}, REJECTED),
    ("strategy unhashable", {"search": {"strategy": ["weighted_fields"]}}, REJECTED),
    ("min_term_length boolean", {"search": {"min_term_length": True}}, REJECTED),
    ("min_term_length zero", {"search": {"min_term_length": 0}}, REJECTED),
    ("min_term_length eleven", {"search": {"min_term_length": 11}}, REJECTED),
    ("min_term_length fraction", {"search": {"min_term_length": 2.5}}, REJECTED),
    ("min_term_length integral float", {"search": {"min_term_length": 2.0}}, ACCEPTED),
    ("min_term_length string", {"search": {"min_term_length": "3"}}, REJECTED),
    ("indexed_fields string", {"search": {"indexed_fields": "name"}}, REJECTED),
    ("indexed_fields empty", {"search": {"indexed_fields": []}}, REJECTED),
    ("indexed_fields number", {"search": {"indexed_fields": [1]}}, REJECTED),
    ("indexed_fields unknown field", {"search": {"indexed_fields": ["owner_team"]}}, REJECTED),
    ("indexed_fields valid", {"search": {"indexed_fields": ["name", "when_not_to_use"]}}, ACCEPTED),
    ("field_weights list", {"search": {"field_weights": [["name", 1]]}}, REJECTED),
    ("field_weights empty", {"search": {"field_weights": {}}}, REJECTED),
    ("field_weights string weight", {"search": {"field_weights": {"name": "4"}}}, REJECTED),
    ("field_weights boolean weight", {"search": {"field_weights": {"name": True}}}, REJECTED),
    ("field_weights negative", {"search": {"field_weights": {"name": -1}}}, REJECTED),
    ("field_weights infinite", {"search": {"field_weights": {"name": float("inf")}}}, REJECTED),
    ("field_weights not a number", {"search": {"field_weights": {"name": float("nan")}}}, REJECTED),
    ("field_weights huge integer", {"search": {"field_weights": {"name": 10**400}}}, REJECTED),
    ("field_weights unknown field", {"search": {"field_weights": {"owner_team": 1}}}, REJECTED),
    ("field_weights valid", {"search": {"field_weights": {"name": 2, "keywords": 0.5}}}, ACCEPTED),
    ("extra_stopwords string", {"search": {"extra_stopwords": "block"}}, REJECTED),
    ("extra_stopwords number", {"search": {"extra_stopwords": [1]}}, REJECTED),
    ("extra_stopwords empty word", {"search": {"extra_stopwords": [""]}}, REJECTED),
    ("reload not an object", {"reload": "ttl"}, REJECTED),
    ("reload unknown key", {"reload": {"interval": 5}}, REJECTED),
    ("reload mode unknown", {"reload": {"mode": "never"}}, REJECTED),
    ("reload mode unhashable", {"reload": {"mode": {}}}, REJECTED),
    ("ttl boolean", {"reload": {"ttl_seconds": True}}, REJECTED),
    ("ttl zero", {"reload": {"ttl_seconds": 0}}, REJECTED),
    ("ttl negative", {"reload": {"ttl_seconds": -1}}, REJECTED),
    ("ttl infinite", {"reload": {"ttl_seconds": float("inf")}}, REJECTED),
    ("ttl not a number", {"reload": {"ttl_seconds": float("nan")}}, REJECTED),
    ("ttl huge integer", {"reload": {"ttl_seconds": 10**400}}, REJECTED),
    ("ttl above one day", {"reload": {"ttl_seconds": 86401}}, REJECTED),
    ("ttl fraction", {"reload": {"ttl_seconds": 0.5}}, ACCEPTED),
    ("mcp not an object", {"mcp": None}, REJECTED),
    ("mcp unknown key", {"mcp": {"transport": "sse"}}, REJECTED),
    ("cache_ttl_ms boolean", {"mcp": {"cache_ttl_ms": False}}, REJECTED),
    ("cache_ttl_ms negative", {"mcp": {"cache_ttl_ms": -1}}, REJECTED),
    ("cache_ttl_ms fraction", {"mcp": {"cache_ttl_ms": 1.5}}, REJECTED),
    ("cache_ttl_ms huge", {"mcp": {"cache_ttl_ms": 10**400}}, REJECTED),
    ("cache_ttl_ms zero", {"mcp": {"cache_ttl_ms": 0}}, ACCEPTED),
    ("cache_scope unknown", {"mcp": {"cache_scope": "everyone"}}, REJECTED),
    ("cache_scope number", {"mcp": {"cache_scope": 1}}, REJECTED),
    ("cache_scope private", {"mcp": {"cache_scope": "private"}}, ACCEPTED),
    ("default_locale unknown", {"mcp": {"default_locale": "fr"}}, REJECTED),
    ("default_locale empty", {"mcp": {"default_locale": ""}}, REJECTED),
    ("default_locale number", {"mcp": {"default_locale": 1}}, REJECTED),
    ("default_locale pt-BR", {"mcp": {"default_locale": "pt-BR"}}, ACCEPTED),
    ("http not an object", {"http": 8100}, REJECTED),
    ("http unknown key", {"http": {"tls": True}}, REJECTED),
    ("host number", {"http": {"host": 1}}, REJECTED),
    ("host empty", {"http": {"host": ""}}, REJECTED),
    ("port boolean", {"http": {"port": True}}, REJECTED),
    ("port string", {"http": {"port": "8100"}}, REJECTED),
    ("port negative", {"http": {"port": -1}}, REJECTED),
    ("port too large", {"http": {"port": 65536}}, REJECTED),
    ("port fraction", {"http": {"port": 80.5}}, REJECTED),
    ("port zero", {"http": {"port": 0}}, ACCEPTED),
]


def loader_accepts(raw: object) -> bool:
    try:
        validate_config(raw, {})
    except ConfigurationError:
        return False
    return True


class TestLoaderAndSchemaAgree(unittest.TestCase):
    def test_hostile_matrix_has_identical_verdicts(self) -> None:
        for label, raw, expected in HOSTILE_MATRIX:
            with self.subTest(label):
                self.assertEqual(loader_accepts(raw), expected, "loader verdict")
                self.assertEqual(is_valid(raw, CONFIG_SCHEMA), expected, "schema verdict")

    def test_non_object_root_is_a_configuration_error(self) -> None:
        for raw in ([], "text", 1, None):
            with self.subTest(raw=raw):
                self.assertFalse(loader_accepts(raw))
                self.assertFalse(is_valid(raw, CONFIG_SCHEMA))

    def test_every_nested_object_in_the_schema_is_closed(self) -> None:
        for name, section in CONFIG_SCHEMA["properties"].items():
            if section.get("type") == "object":
                self.assertIs(section.get("additionalProperties"), False, name)

    def test_examples_validate_against_schema_and_loader(self) -> None:
        for example in sorted((BLOCK_ROOT / "examples").glob("*.json")):
            with self.subTest(example.name):
                raw = json.loads(example.read_text(encoding="utf-8"))
                self.assertTrue(is_valid(raw, CONFIG_SCHEMA))
                load_config(example, {})


class TestEnvironmentOverrides(unittest.TestCase):
    def test_port_must_be_ascii_digits_in_range(self) -> None:
        for value in ("\u00b2", "\u0663", "-1", "65536", "80.0", " 80", ""):
            with self.subTest(value=value):
                with self.assertRaises(ConfigurationError):
                    validate_config({}, {"CATALOG_PORT": value})
        self.assertEqual(validate_config({}, {"CATALOG_PORT": "0"}).http.port, 0)

    def test_empty_host_is_rejected(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config({}, {"CATALOG_HOST": ""})

    def test_roots_override_rejects_nul_byte(self) -> None:
        with self.assertRaises(ConfigurationError):
            validate_config({}, {"CATALOG_ROOTS": "a\x00b"})


class TestConfigFile(unittest.TestCase):
    def _load_text(self, text: str):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(text, encoding="utf-8")
            return load_config(path, {})

    def test_deeply_nested_file_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            self._load_text("[" * 200_000)

    def test_non_finite_literals_are_rejected(self) -> None:
        for literal in ("NaN", "Infinity", "-Infinity", "1e400"):
            with self.subTest(literal=literal):
                with self.assertRaises(ConfigurationError):
                    self._load_text('{"reload": {"ttl_seconds": %s}}' % literal)

    def test_missing_file_is_a_configuration_error(self) -> None:
        with self.assertRaises(ConfigurationError):
            load_config(Path(tempfile.gettempdir()) / "catalog-config-that-does-not-exist.json", {})

    def test_integral_float_is_normalized_to_integer(self) -> None:
        config = self._load_text('{"search": {"min_term_length": 2.0}, "http": {"port": 0.0}}')
        self.assertIsInstance(config.search.min_term_length, int)
        self.assertIsInstance(config.http.port, int)


if __name__ == "__main__":
    unittest.main()
