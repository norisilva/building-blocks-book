"""R06 (block isolation) and R11 (hexagonal boundaries) against import bypass attempts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.fixtures import make_block
from verifier.rules import r06_block_isolation, r11_hexagonal_boundaries

BOTO = {"optional_dependencies": ["boto3"]}


class ImportRuleCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_rule(self, rule, files: dict[str, str], descriptor: dict | None = None) -> list:
        block_dir = make_block(self.root, files=files, descriptor=descriptor)
        return rule(block_dir, {}, {"sample", "other"})

    def assert_flags(self, rule, files: dict[str, str], descriptor: dict | None = None) -> None:
        violations = self.run_rule(rule, files, descriptor)
        self.assertTrue(violations, f"expected a violation for {files}")
        only_file = next(iter(files))
        self.assertTrue(all(v.file == only_file and v.line for v in violations), violations)

    def assert_clean(self, rule, files: dict[str, str], descriptor: dict | None = None) -> None:
        self.assertEqual(self.run_rule(rule, files, descriptor), [])


class TestR11RelativeAndIndirectImports(ImportRuleCase):
    def test_relative_import_of_adapters_from_domain(self) -> None:
        self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": "from ..adapters.outbound import store\n"})

    def test_relative_from_parent_import_layer(self) -> None:
        self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": "from .. import adapters\n"})

    def test_absolute_from_package_import_layer(self) -> None:
        self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": "from sample import adapters as a\n"})

    def test_star_import_from_package(self) -> None:
        self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": "from sample import *\n"})

    def test_import_inside_function_is_seen(self) -> None:
        source = "def load():\n    import sample.adapters.outbound\n"
        self.assert_flags(r11_hexagonal_boundaries, {"sample/application/bad.py": source})

    def test_sibling_relative_import_is_allowed(self) -> None:
        files = {"sample/domain/ok.py": "from . import models\nfrom .models import Thing\n", "sample/domain/models.py": "Thing = 1\n"}
        self.assert_clean(r11_hexagonal_boundaries, files)

    def test_package_constant_is_allowed(self) -> None:
        self.assert_clean(r11_hexagonal_boundaries, {"sample/domain/ok.py": "from sample import BLOCK_NAME\n"})


class TestR11LayerMatrix(ImportRuleCase):
    def test_forbidden_directions(self) -> None:
        cases = {
            "sample/domain/bad.py": ("import sample.ports.outbound\n", "from sample.application import service\n"),
            "sample/ports/bad.py": ("from sample.application import service\n", "from sample.config import loader\n"),
            "sample/application/bad.py": (
                "from sample.config.loader import load\n",
                "from sample import bootstrap\n",
                "import sample.bootstrap\n",
                "from sample.helpers import tool\n",
                "from sample import helpers\n",
            ),
        }
        for rel, sources in cases.items():
            for index, source in enumerate(sources):
                with self.subTest(rel=rel, source=source):
                    self.root = self.root / f"{Path(rel).parts[1]}{index}"
                    self.assert_flags(r11_hexagonal_boundaries, {rel: source, "sample/helpers.py": ""})

    def test_allowed_directions(self) -> None:
        files = {
            "sample/ports/ok.py": "from sample.domain import models\n",
            "sample/application/ok.py": "from sample.domain import models\nfrom sample.ports import ok\nimport os\n",
            "sample/adapters/outbound/ok.py": "from sample.application import ok\nfrom sample.config import loader\n",
            "sample/bootstrap.py": "from sample.adapters.outbound import ok\n",
        }
        self.assert_clean(r11_hexagonal_boundaries, files)

    def test_domain_may_not_import_io_modules(self) -> None:
        sources = ("import os\n", "import os.path\n", "from urllib import request\n", "import http.client\n", "import sqlite3\n",
                   "import socket\n", "import subprocess\n", "import shutil\n", "import ssl\n")
        for index, source in enumerate(sources):
            with self.subTest(source=source):
                self.root = self.root / f"io{index}"
                self.assert_flags(r11_hexagonal_boundaries, {"sample/domain/bad.py": source})


class TestR11PackageRootBinding(ImportRuleCase):
    def test_inner_layer_may_not_bind_the_package_root(self) -> None:
        sources = (
            "import sample\n\ndef reach():\n    return sample.adapters.outbound.store\n",
            "import sample as own\n",
            "import sample.domain.models\n\nstore = sample.adapters.outbound.store\n",
            "import os, sample\n",
        )
        for layer in ("domain", "ports", "application"):
            for index, source in enumerate(sources):
                with self.subTest(layer=layer, source=source):
                    self.root = self.root / f"{layer}{index}"
                    self.assert_flags(r11_hexagonal_boundaries, {f"sample/{layer}/bad.py": source, "sample/domain/models.py": ""})

    def test_aliased_import_of_an_allowed_module_binds_only_that_module(self) -> None:
        files = {"sample/application/ok.py": "import sample.domain.models as models\n", "sample/domain/models.py": ""}
        self.assert_clean(r11_hexagonal_boundaries, files)

    def test_outer_layers_may_bind_the_package_root(self) -> None:
        files = {"sample/adapters/outbound/ok.py": "import sample\n", "sample/bootstrap.py": "import sample\n"}
        self.assert_clean(r11_hexagonal_boundaries, files)


class TestR06Isolation(ImportRuleCase):
    def test_cross_block_import(self) -> None:
        self.assert_flags(r06_block_isolation, {"sample/domain/bad.py": "import other\n"})

    def test_relative_import_escaping_the_block(self) -> None:
        self.assert_flags(r06_block_isolation, {"sample/domain/bad.py": "from .... import other\n"})

    def test_relative_import_inside_the_block_is_allowed(self) -> None:
        self.assert_clean(r06_block_isolation, {"sample/adapters/outbound/ok.py": "from ...domain import models\nfrom . import x\n"})

    def test_tests_may_import_own_tests_package(self) -> None:
        self.assert_clean(r06_block_isolation, {"tests/test_ok.py": "from tests import helpers\nimport sample\n"})

    def test_third_party_needs_declaration(self) -> None:
        self.assert_flags(r06_block_isolation, {"sample/adapters/outbound/aws.py": "def connect():\n    import boto3\n"})

    def test_declared_third_party_only_in_outbound_adapters(self) -> None:
        source = "def connect():\n    import boto3\n    from botocore.exceptions import ClientError\n"
        deps = {"optional_dependencies": ["boto3", "botocore"]}
        self.assert_clean(r06_block_isolation, {"sample/adapters/outbound/aws.py": source}, deps)
        for index, rel in enumerate(("sample/application/bad.py", "sample/adapters/bad.py", "sample/bootstrap.py", "tests/test_bad.py")):
            with self.subTest(rel=rel):
                self.root = self.root / f"layer{index}"
                self.assert_flags(r06_block_isolation, {rel: source}, deps)

    def test_undeclared_third_party_next_to_a_declared_one(self) -> None:
        self.assert_flags(r06_block_isolation, {"sample/adapters/outbound/aws.py": "import requests\n"}, BOTO)

    def test_malformed_optional_dependencies_do_not_crash(self) -> None:
        self.assert_flags(r06_block_isolation, {"sample/adapters/outbound/aws.py": "import boto3\n"}, {"optional_dependencies": "boto3"})

    def test_dynamic_import_and_code_execution(self) -> None:
        sources = (
            'import importlib\nboto3 = importlib.import_module("boto3")\n',
            'import importlib as il\nloader = il.import_module\n',
            'from importlib import import_module as load\n',
            'boto3 = __import__("boto3")\n',
            'import builtins\nbuiltins.__import__("other")\n',
            'exec("import other")\n',
            'value = eval("1")\n',
            'run = exec\n',
        )
        for index, source in enumerate(sources):
            for rel in ("sample/adapters/outbound/bad.py", "tests/test_bad.py"):
                with self.subTest(source=source, rel=rel):
                    self.root = self.root / f"dyn{index}"
                    self.assert_flags(r06_block_isolation, {rel: source}, BOTO)

    def test_indirect_dynamic_import_variants(self) -> None:
        sources = (
            'from importlib import *\nimport_module("other.domain")\n',
            'from builtins import *\n',
            'import_module("other.domain")\n',
            'import importlib\ngetattr(importlib, "import_" + "module")("other")\n',
            'import importlib.util\nspec = importlib.util.find_spec("other")\n',
            'from importlib import util\n',
            'from importlib.machinery import SourceFileLoader\n',
            'import pkgutil\npkgutil.resolve_name("other.domain")\n',
            'from pkgutil import resolve_name\n',
            'import runpy\nrunpy.run_module("other")\n',
            'import zipimport\n',
            'import builtins\ngetattr(builtins, "ex" + "ec")("import other")\n',
            'getattr(__builtins__, "ex" + "ec")("import other")\n',
            'code = compile("import other", "x", "exec")\n',
            'other = __loader__.load_module("other")\n',
            'loader = __spec__.loader\n',
        )
        for index, source in enumerate(sources):
            for rel in ("sample/domain/bad.py", "tests/test_bad.py"):
                with self.subTest(source=source, rel=rel):
                    self.root = self.root / f"indirect{index}"
                    self.assert_flags(r06_block_isolation, {rel: source})

    def test_import_system_state_of_sys_is_off_limits_in_block_code(self) -> None:
        sources = (
            'import sys\nother = sys.modules["other"]\n',
            'import sys as system\nother = system.modules.get("other")\n',
            'from sys import modules\n',
            'from sys import *\n',
            'import sys\nfinder = sys.meta_path[0]\n',
            'import sys\nhooks = sys.path_hooks\n',
            'import sys\ncache = sys.path_importer_cache\n',
        )
        for index, source in enumerate(sources):
            with self.subTest(source=source):
                self.root = self.root / f"sys{index}"
                self.assert_flags(r06_block_isolation, {"sample/domain/bad.py": source})

    def test_tests_may_patch_sys_modules(self) -> None:
        source = 'import sys\nfrom unittest import mock\n\npatch = mock.patch.dict(sys.modules, {"boto3": None})\n'
        self.assert_clean(r06_block_isolation, {"tests/test_ok.py": source})

    def test_ordinary_sys_and_regex_use_is_allowed(self) -> None:
        source = 'import re\nimport sys\n\nPATTERN = re.compile("a")\nARGS = sys.argv\nsys.stderr.write("x")\n'
        self.assert_clean(r06_block_isolation, {"sample/adapters/outbound/ok.py": source})

    def test_method_named_eval_on_an_object_is_allowed(self) -> None:
        self.assert_clean(r06_block_isolation, {"sample/domain/ok.py": "def run(model):\n    return model.eval()\n"})

    def test_unparseable_file_is_a_violation(self) -> None:
        violations = self.run_rule(r06_block_isolation, {"sample/domain/bad.py": "import other\ndef broken(:\n"})
        self.assertEqual([v.file for v in violations], ["sample/domain/bad.py"])

    def test_pyw_files_are_scanned(self) -> None:
        self.assert_flags(r06_block_isolation, {"sample/domain/bad.pyw": "import other\n"})

    def test_code_in_data_like_directories_is_scanned(self) -> None:
        for index, folder in enumerate(("local-data", ".pytest_cache", "__pycache__")):
            with self.subTest(folder=folder):
                self.root = self.root / f"dir{index}"
                self.assert_flags(r06_block_isolation, {f"{folder}/bad.py": "import other\n"})


if __name__ == "__main__":
    unittest.main()
