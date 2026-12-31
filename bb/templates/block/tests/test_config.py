"""Tests of the configuration loader and of its agreement with the schema and the example."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from __NAME__.config.loader import DEFAULTS, ConfigurationError, load_config, validate_config

BLOCK_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((BLOCK_ROOT / "contracts/config.schema.json").read_text(encoding="utf-8"))


class TestConfigLoader(unittest.TestCase):
    def test_defaults_apply_and_match_the_schema_defaults(self) -> None:
        self.assertEqual(validate_config({}), DEFAULTS)
        self.assertEqual({name: spec["default"] for name, spec in SCHEMA["properties"].items()}, DEFAULTS)

    def test_shipped_example_is_valid(self) -> None:
        config = load_config(BLOCK_ROOT / "examples/minimal.config.json", {})
        self.assertEqual(set(config), set(SCHEMA["properties"]))

    def test_environment_overrides_the_file(self) -> None:
        config = load_config(None, {"__ENV___HOST": "0.0.0.0", "__ENV___PORT": "0"})
        self.assertEqual(config, {"host": "0.0.0.0", "port": 0})

    def test_hostile_values_are_rejected_with_configuration_error(self) -> None:
        hostile = ([], {"extra": 1}, {"port": True}, {"port": 65536}, {"port": -1}, {"port": "80"}, {"host": ""}, {"host": 1})
        for raw in hostile:
            with self.subTest(raw=raw), self.assertRaises(ConfigurationError):
                validate_config(raw)

    def test_bad_environment_port_and_missing_file_are_configuration_errors(self) -> None:
        with self.assertRaises(ConfigurationError):
            load_config(None, {"__ENV___PORT": "eighty"})
        with self.assertRaises(ConfigurationError):
            load_config(BLOCK_ROOT / "no-such-file.json", {})


if __name__ == "__main__":
    unittest.main()
