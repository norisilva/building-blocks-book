"""Builds a minimal synthetic block on disk so each rule can be tested in isolation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LAYERS = ("domain", "ports", "application", "adapters", "adapters/outbound", "config")


def make_block(root: Path, name: str = "sample", files: dict[str, str] | None = None, descriptor: dict[str, Any] | None = None) -> Path:
    """Create ``root/name`` with the hexagonal package skeleton plus the given extra files."""
    block_dir = root / name
    package = block_dir / name
    for layer in LAYERS:
        (package / layer).mkdir(parents=True, exist_ok=True)
        (package / layer / "__init__.py").write_text("", encoding="utf-8")
    (package / "__init__.py").write_text('BLOCK_NAME = "sample"\n', encoding="utf-8")
    (package / "bootstrap.py").write_text("", encoding="utf-8")
    (block_dir / "tests").mkdir()
    (block_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (block_dir / "block.json").write_text(json.dumps({"name": name, **(descriptor or {})}), encoding="utf-8")
    for rel, text in (files or {}).items():
        target = block_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return block_dir


VALID_DESCRIPTOR: dict[str, Any] = {
    "schema": "block/2",
    "name": "sample",
    "title": "Sample",
    "version": "1.0.0",
    "status": "stable",
    "purpose": "Synthetic block used by the verifier tests.",
    "shape": "network-service",
    "owner_team": {"name": "platform", "contact": "platform@example.invalid"},
    "contracts": [{"name": "api", "type": "openapi", "path": "contracts/openapi.json"}],
    "configuration": {"schema": "contracts/config.schema.json", "environment_variables": ["SAMPLE_CONFIG"]},
    "run_command": "python -m sample",
    "health_endpoint": "/health",
    "uses": [],
    "failure_modes": {"modes": ["storage unavailable"], "isolation": "each request fails alone", "consumer_action": "retry later with backoff"},
    "portability": {"local_mode_depends_on_provider": False, "exception": None},
    "infrastructure": {"terraform": None},
    "i18n": {"pt-BR": {"title": "Amostra", "purpose": "Bloco sintético dos testes.", "keywords": ["amostra"]}},
}

CONFIG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["port"],
    "properties": {"port": {"type": "integer", "minimum": 0, "maximum": 65535}},
}

OPENAPI: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Sample", "version": "1.0.0"},
    "paths": {
        "/items/{item_id}": {
            "parameters": [{"$ref": "#/components/parameters/ItemId"}],
            "get": {"responses": {"200": {"description": "ok"}}},
        }
    },
    "components": {"parameters": {"ItemId": {"name": "item_id", "in": "path", "required": True, "schema": {"type": "string"}}}},
}

README_EN = (
    "# Sample\n\n## Purpose and Boundary\n\nText.\n\n## Golden Path\n\n```\npython -m sample\n```\n\n"
    "## Customization Levels\n\nText.\n\n## Failure Modes\n\nText.\n"
)
README_PT = (
    "# Amostra\n\n## Propósito e Fronteira\n\nTexto.\n\n## Golden Path\n\n```\npython -m sample\n```\n\n"
    "## Níveis de Personalização\n\nTexto.\n\n## Modos de Falha\n\nTexto.\n"
)

VALID_FILES: dict[str, str] = {
    "SPEC.md": "# Sample\n",
    "SPEC.pt-BR.md": "# Amostra\n",
    "README.md": README_EN,
    "README.pt-BR.md": README_PT,
    "CHANGELOG.md": "# Changelog\n\n## 1.0.0\n",
    "sample/__main__.py": "from sample.bootstrap import main\n\nmain()\n",
    "sample/bootstrap.py": "def main() -> None:\n    return None\n",
    "tests/test_sample.py": "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n",
    "contracts/openapi.json": json.dumps(OPENAPI),
    "contracts/config.schema.json": json.dumps(CONFIG_SCHEMA),
    "examples/minimal.config.json": '{"port": 8080}',
}


def make_valid_block(root: Path, files: dict[str, str] | None = None, descriptor: dict[str, Any] | None = None) -> Path:
    """Create a block that satisfies the structural rules; ``files`` and ``descriptor`` override the valid defaults."""
    return make_block(root, files={**VALID_FILES, **(files or {})}, descriptor={**VALID_DESCRIPTOR, **(descriptor or {})})


TERRAFORM_FILES: dict[str, str] = {
    **{f"terraform/{name}": "# module\n" for name in ("main.tf", "outputs.tf", "locals.tf", "versions.tf")},
    "terraform/variables.tf": 'variable "profile" {\n  type = string\n}\n\nvariable "tags" {\n  type = map(string)\n}\n',
    "terraform/examples/minimal/main.tf": "# minimal\n",
    "terraform/examples/production/main.tf": "# production\n",
    "terraform/tests/defaults.tftest.hcl": 'run "plan" {\n  command = plan\n}\n',
    "terraform/PORTABILITY-EXCEPTION.md": "# Portability exception\n\n" + "This module provisions resources of one cloud provider. " * 5,
}

PORTABILITY_EXCEPTION: dict[str, Any] = {
    "local_mode_depends_on_provider": False,
    "exception": {
        "provider": "one specific cloud provider",
        "reason": "managed queues are operated by the provider",
        "exit_cost": "rewrite the module for another broker",
    },
}
