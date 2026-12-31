"""The product imports only the standard library and itself; the decision opens no file or connection."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
PRODUCT = CHALLENGE_ROOT / "skeleton" / "product"
REFERENCE = CHALLENGE_ROOT / "reference-solution" / "decision.py"
ALLOWED = sys.stdlib_module_names | {"product"}
DYNAMIC_LOADERS = {"importlib", "imp", "runpy", "pkgutil", "zipimport"}
PURE_MODULES = {
    "__future__", "collections", "copy", "dataclasses", "datetime", "decimal", "enum", "fractions",
    "functools", "itertools", "math", "operator", "re", "string", "typing", "unicodedata",
}
FORBIDDEN_NAMES = {"open", "eval", "exec", "compile", "__import__", "__builtins__"}


def forbidden_imports(code: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module] if node.level == 0 else ["." * node.level] if node.level > 1 else []
        elif isinstance(node, ast.Name) and node.id == "__import__":
            names = ["__import__"]
        else:
            continue
        for name in names:
            root = name.partition(".")[0]
            if root not in ALLOWED or root in DYNAMIC_LOADERS:
                found.append(name)
    return found


def external_accesses(code: str) -> list[str]:
    """What could open a file or a connection in the decision code. Catches carelessness, not evasion."""
    found = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if not _is_pure(alias.name)]
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            found += [] if _is_pure(module) else [module]
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            found.append(node.id)
    return found


def _is_pure(module: str) -> bool:
    return module.partition(".")[0] in PURE_MODULES


class TestBoundary(unittest.TestCase):
    def test_product_imports_no_block_and_no_tool(self) -> None:
        files = sorted(PRODUCT.rglob("*.py"))
        self.assertIn(PRODUCT / "decision.py", files)
        for path in [*files, REFERENCE]:
            with self.subTest(file=path.name):
                self.assertEqual(forbidden_imports(path.read_text(encoding="utf-8-sig")), [])

    def test_the_check_recognizes_what_is_forbidden(self) -> None:
        for code in (
            "import ingestion", "from idempotency.store import X", "import json, catalog",
            "from .. import x", "import importlib", "def f():\n    import communication",
            "__import__('distributor')", "import boto3", "from runtime import x",
        ):
            with self.subTest(code=code):
                self.assertEqual(len(forbidden_imports(code)), 1)

    def test_the_check_accepts_the_standard_library_and_the_package_itself(self) -> None:
        code = "import json\nfrom http.server import X\nfrom . import decision\nfrom product.decision import Y"
        self.assertEqual(forbidden_imports(code), [])

    def test_decide_opens_no_file_and_no_connection(self) -> None:
        for path in (PRODUCT / "decision.py", REFERENCE):
            with self.subTest(file=path.parent.name):
                self.assertEqual(external_accesses(path.read_text(encoding="utf-8-sig")), [])

    def test_the_check_recognizes_file_and_connection(self) -> None:
        for code, expected in (
            ("import socket, urllib.request", ["socket", "urllib.request"]),
            ("def decide(order):\n    return open('x')", ["open"]),
            ("read = open", ["open"]),
            ("def decide(order):\n    from pathlib import Path", ["pathlib"]),
            ("from http.client import HTTPConnection", ["http.client"]),
            ("import os, sqlite3", ["os", "sqlite3"]),
            ("from . import server", ["."]),
            ("eval('1')", ["eval"]),
        ):
            with self.subTest(code=code):
                self.assertEqual(external_accesses(code), expected)

    def test_the_check_accepts_pure_modules(self) -> None:
        code = "import re\nfrom decimal import Decimal\nfrom collections.abc import Mapping"
        self.assertEqual(external_accesses(code), [])


if __name__ == "__main__":
    unittest.main()
