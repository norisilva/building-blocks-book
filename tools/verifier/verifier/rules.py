"""Sixteen deterministic Architectural Fitness Functions verifying building blocks v2."""

from __future__ import annotations

import ast
import io
import json
import os
import posixpath
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from verifier import hcl, jsonschema
from verifier.contracts import check_contract
from verifier.imports import (
    STAR,
    ImportRef,
    builtin_calls,
    dynamic_code_references,
    import_state_references,
    parse_source,
    resolve_imports,
    root_constants,
    source_encoding_problem,
)

IGNORED_DIRS = {"__pycache__", ".terraform", "local-data", ".pytest_cache"}
NON_SOURCE_DIRS = {".terraform", ".git"}
PYTHON_SUFFIXES = {".py", ".pyw"}
OUTBOUND_ADAPTERS = ("adapters", "outbound")
LAYER_MAY_IMPORT = {
    "domain": {"domain"},
    "ports": {"domain", "ports"},
    "application": {"domain", "ports", "application"},
}
DOMAIN_FORBIDDEN_STDLIB = {
    "sqlite3", "socket", "http", "urllib", "subprocess", "os", "shutil", "ssl",
    "io", "tempfile", "glob", "smtplib", "ftplib", "asyncio", "selectors",
}  # fmt: skip
DOMAIN_FORBIDDEN_SUBMODULES = {"logging.handlers"}
DOMAIN_FORBIDDEN_BUILTINS = frozenset({"open", "print", "input"})
ROOT_MAY_NOT_IMPORT = {"adapters", "application"}
SCHEMA_REL_PATH = "catalog/contracts/block.schema.json"
BUNDLED_SCHEMA_PATH = Path(__file__).with_name("block.schema.json")
PACKAGE_LAYERS = {"domain", "ports", "application", "adapters", "config"}
REQUIRED_PORTABILITY_FIELDS = ("provider", "reason", "exit_cost")
REQUIRED_FAILURE_FIELDS = ("modes", "isolation", "consumer_action")
REQUIRED_TERRAFORM_FILES = (
    "main.tf",
    "variables.tf",
    "outputs.tf",
    "locals.tf",
    "versions.tf",
    "examples/minimal/main.tf",
    "examples/production/main.tf",
)
REQUIRED_TERRAFORM_VARIABLES = ("profile", "tags")
MIN_TEXT_LENGTH = 15
MIN_EXCEPTION_DOC_LENGTH = 200
REQUIRED_README_SECTIONS_EN = ("Purpose and Boundary", "Golden Path", "Customization Levels", "Failure Modes")
REQUIRED_README_SECTIONS_PT = (
    "Prop\u00f3sito e Fronteira",
    "Golden Path",
    "N\u00edveis de Personaliza\u00e7\u00e3o",
    "Modos de Falha",
)
BILINGUAL_DOCS = (("README.md", "README.pt-BR.md"), ("SPEC.md", "SPEC.pt-BR.md"))
TRANSLATED_FIELDS = ("title", "purpose")
HEADING_RE = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
FENCE_MARKERS = ("```", "~~~")
STRING_TOKEN_TYPES = {
    getattr(tokenize, name)
    for name in ("STRING", "FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END", "TSTRING_START", "TSTRING_MIDDLE", "TSTRING_END")
    if hasattr(tokenize, name)
}

_NUM = r"(0|[1-9]\d*)"
_PRE = r"(0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER_RE = re.compile(
    rf"{_NUM}\.{_NUM}\.{_NUM}(-{_PRE}(\.{_PRE})*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?",
    re.ASCII,
)


@dataclass(frozen=True)
class Violation:
    block: str
    rule: str
    detail: str
    file: str | None = None
    line: int | None = None


def list_blocks(blocks_dir: Path) -> list[Path]:
    if not blocks_dir.is_dir():
        return []
    return sorted(
        (p for p in blocks_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in IGNORED_DIRS),
        key=lambda p: p.name,
    )


def verify_all(blocks_dir: Path) -> list[Violation]:
    violations: list[Violation] = []
    try:
        catalog_schema = load_block_schema(blocks_dir)
        schema = _load_bundled_schema()
    except ValueError as err:
        return [Violation("catalog", "R02", str(err), "contracts/block.schema.json")]
    if catalog_schema != schema:
        detail = f"{SCHEMA_REL_PATH} differs from the copy bundled with the verifier, which is the one applied"
        violations.append(Violation("catalog", "R02", detail, "contracts/block.schema.json"))

    blocks = list_blocks(blocks_dir)
    all_names = {b.name for b in blocks}
    for block_dir in blocks:
        for rule in RULES:
            violations.extend(_run_rule(rule, block_dir, schema, all_names))
    return violations


def _run_rule(rule: Any, block_dir: Path, schema: dict[str, Any], all_names: set[str]) -> list[Violation]:
    """A file the rule cannot evaluate fails the rule instead of ending the run with a traceback."""
    try:
        return rule(block_dir, schema, all_names)
    except RecursionError:
        return [Violation(block_dir.name, rule_id(rule), "a file of the block is nested too deeply to be verified")]
    except Exception as error:
        return [Violation(block_dir.name, rule_id(rule), f"rule could not be evaluated: {type(error).__name__}")]


def r01_structure(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    name = block_dir.name
    required_files = (
        "block.json",
        "SPEC.md",
        "SPEC.pt-BR.md",
        "README.md",
        "README.pt-BR.md",
        "CHANGELOG.md",
        "tests/__init__.py",
        f"{name}/__init__.py",
        f"{name}/__main__.py",
        f"{name}/bootstrap.py",
    )
    required_dirs = (
        "contracts",
        f"{name}/domain",
        f"{name}/ports",
        f"{name}/application",
        f"{name}/adapters",
        f"{name}/config",
    )
    out = [Violation(name, "R01", f"missing directory {d}/") for d in required_dirs if not (block_dir / d).is_dir()]
    for rel in required_files:
        problem = _file_problem(block_dir / rel)
        if problem:
            out.append(Violation(name, "R01", f"{problem} {rel}", rel))
    if not any(_defines_test(p) for p in sorted((block_dir / "tests").glob("test_*.py"))):
        out.append(Violation(name, "R01", "no tests/test_*.py defines a test function", "tests"))
    for extra in _unknown_layers(block_dir / name):
        out.append(Violation(name, "R01", f"unknown layer directory {name}/{extra}/", f"{name}/{extra}"))
    return out


def _file_problem(path: Path) -> str | None:
    if not path.is_file():
        return "missing file"
    may_be_empty = path.name == "__init__.py"
    if not may_be_empty and not path.read_text(encoding="utf-8-sig", errors="replace").strip():
        return "empty file"
    return None


def _defines_test(test_file: Path) -> bool:
    tree = parse_source(test_file)
    if tree is None:
        return False
    functions = (node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return any(node.name.startswith("test") for node in functions)


def _unknown_layers(package_dir: Path) -> list[str]:
    if not package_dir.is_dir():
        return []
    known = PACKAGE_LAYERS | IGNORED_DIRS
    return sorted(p.name for p in package_dir.iterdir() if p.is_dir() and p.name not in known)


def r02_descriptor(block_dir: Path, schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    desc = _read_descriptor(block_dir)
    if desc is None:
        return [Violation(block_dir.name, "R02", "block.json missing or unreadable", "block.json")]
    return [Violation(block_dir.name, "R02", message, "block.json") for message in jsonschema.validate(desc, schema)]


def r03_name(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    desc = _read_descriptor(block_dir)
    if desc is None or desc.get("name") == block_dir.name:
        return []
    return [Violation(block_dir.name, "R03", f"name {desc.get('name')!r} differs from folder", "block.json")]


def r04_version(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    """The version is semantic and has its own heading in CHANGELOG.md."""
    desc = _read_descriptor(block_dir)
    if desc is None:
        return []
    ver = desc.get("version")
    if not isinstance(ver, str) or not SEMVER_RE.fullmatch(ver):
        return [Violation(block_dir.name, "R04", f"invalid semantic version {ver!r}", "block.json")]
    if _changelog_has_heading(block_dir / "CHANGELOG.md", ver):
        return []
    return [Violation(block_dir.name, "R04", f"version {ver} has no heading in CHANGELOG.md", "CHANGELOG.md")]


def _changelog_has_heading(changelog: Path, version: str) -> bool:
    if not changelog.is_file():
        return False
    heading = re.compile(rf"^#+[ \t]+\[?v?{re.escape(version)}\]?(?![0-9A-Za-z.+-])", re.MULTILINE)
    return heading.search(changelog.read_text(encoding="utf-8-sig", errors="replace")) is not None


def r05_contract_paths(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    """Declared contracts exist, are unique, pass the meta-check of their type and cover every file under contracts/."""
    desc = _read_descriptor(block_dir) or {}
    declared = _declared_contracts(desc)
    out: list[Violation] = []
    seen: set[str] = set()
    for cname, kind, path in declared:
        if cname is not None and str(cname) in seen:
            out.append(Violation(block_dir.name, "R05", f"duplicate contract name {cname!r}", "block.json"))
        seen.add(str(cname))
        out.extend(_contract_file_violations(block_dir, kind, path))
    declared_paths = {_normalized(path) for _, _, path in declared if isinstance(path, str)}
    for rel in _contract_files(block_dir):
        if rel not in declared_paths:
            out.append(Violation(block_dir.name, "R05", f"{rel} is not declared in block.json", rel))
    return out + _facade_config_schema(block_dir)


def _facade_config_schema(block_dir: Path) -> list[Violation]:
    """A configuration schema that constrains nothing accepts every example, so it must describe an object."""
    schema = _config_schema(block_dir)
    if schema is None or not isinstance(schema, dict):
        return []
    properties = schema.get("properties")
    if schema.get("type") == "object" and isinstance(properties, dict) and properties:
        return []
    rel = _normalized(_read_descriptor(block_dir)["configuration"]["schema"])
    return [Violation(block_dir.name, "R05", f"{rel}: must declare type object with non-empty properties", rel)]


def _declared_contracts(desc: dict[str, Any]) -> list[tuple[Any, Any, Any]]:
    """(name, type, path) of each ``contracts`` item, plus the configuration schema when it is not listed there."""
    contracts = desc.get("contracts") if isinstance(desc.get("contracts"), list) else []
    declared = [(c.get("name"), c.get("type"), c.get("path")) for c in contracts if isinstance(c, dict)]
    configuration = desc.get("configuration")
    cfg_schema = configuration.get("schema") if isinstance(configuration, dict) else None
    listed = {_normalized(path) for _, _, path in declared if isinstance(path, str)}
    if cfg_schema is not None and not (isinstance(cfg_schema, str) and _normalized(cfg_schema) in listed):
        declared.append((None, "json-schema", cfg_schema))
    return declared


def _contract_file_violations(block_dir: Path, kind: Any, path: Any) -> list[Violation]:
    err = _check_json_path(block_dir, path)
    if err:
        return [Violation(block_dir.name, "R05", err, "block.json")]
    document = _load_json(block_dir / path)
    rel = _normalized(path)
    return [Violation(block_dir.name, "R05", f"{rel}: {problem}", rel) for problem in check_contract(kind, document)]


def _contract_files(block_dir: Path) -> list[str]:
    contracts_dir = block_dir / "contracts"
    if not contracts_dir.is_dir():
        return []
    return [p.relative_to(block_dir).as_posix() for p in _walk(contracts_dir) if p.is_file()]


def _normalized(rel_path: str) -> str:
    return posixpath.normpath(rel_path.replace("\\", "/"))


def r06_block_isolation(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    name = block_dir.name
    optional = _optional_dependencies(block_dir)
    out: list[Violation] = []
    for py_file in _iter_python_files(block_dir):
        rel = py_file.relative_to(block_dir).as_posix()
        package = tuple(rel.split("/")[:-1])
        tree = parse_source(py_file)
        if tree is None:
            out.append(Violation(name, "R06", f"{rel} cannot be parsed as Python, so its imports cannot be verified", rel))
            continue
        encoding_problem = source_encoding_problem(py_file)
        if encoding_problem:
            out.append(Violation(name, "R06", f"{rel}:1 {encoding_problem}", rel, 1))
        allowed = _allowed_roots(name, package, optional)
        for ref in resolve_imports(tree, package):
            if ref.escapes_root or ref.module.split(".")[0] not in allowed:
                out.append(Violation(name, "R06", f"{rel}:{ref.line} imports forbidden module {ref.module}", rel, ref.line))
        hidden = dynamic_code_references(tree) + ([] if package[:1] == ("tests",) else import_state_references(tree))
        for line, what in sorted(hidden):
            out.append(Violation(name, "R06", f"{rel}:{line} uses {what}, which hides imports from static verification", rel, line))
    return out


def _optional_dependencies(block_dir: Path) -> set[str]:
    declared = (_read_descriptor(block_dir) or {}).get("optional_dependencies")
    if not isinstance(declared, list):
        return set()
    return {dep for dep in declared if isinstance(dep, str)}


def _allowed_roots(block_name: str, package: tuple[str, ...], optional: set[str]) -> set[str]:
    allowed = sys.stdlib_module_names | {block_name}
    if package[:1] == ("tests",):
        allowed |= {"tests"}
    if package[:3] == (block_name, *OUTBOUND_ADAPTERS):
        allowed |= optional
    return allowed


def r07_portability_exception(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    desc = _read_descriptor(block_dir) or {}
    name = block_dir.name
    tf_dir = block_dir / "terraform"
    infra_tf = (desc.get("infrastructure") or {}).get("terraform") if isinstance(desc.get("infrastructure"), dict) else None
    if not tf_dir.is_dir():
        dangling = infra_tf is not None
        return [Violation(name, "R07", "infrastructure.terraform set without terraform/ directory", "block.json")] if dangling else []
    out: list[Violation] = []
    exc_rel = "terraform/PORTABILITY-EXCEPTION.md"
    if _text_length(block_dir / exc_rel) < MIN_EXCEPTION_DOC_LENGTH:
        detail = f"{exc_rel} is missing or shorter than {MIN_EXCEPTION_DOC_LENGTH} characters"
        out.append(Violation(name, "R07", detail, exc_rel))
    port = desc.get("portability") if isinstance(desc.get("portability"), dict) else {}
    exc_meta = port.get("exception") if isinstance(port.get("exception"), dict) else {}
    out.extend(_short_text_violations(name, "R07", "portability.exception", exc_meta, REQUIRED_PORTABILITY_FIELDS))
    return out


def r08_failure_modes(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    desc = _read_descriptor(block_dir)
    if desc is None:
        return []
    fm = desc.get("failure_modes") if isinstance(desc.get("failure_modes"), dict) else {}
    return _short_text_violations(block_dir.name, "R08", "failure_modes", fm, REQUIRED_FAILURE_FIELDS)


def _short_text_violations(block: str, rule: str, section: str, values: dict[str, Any], fields: tuple[str, ...]) -> list[Violation]:
    return [
        Violation(block, rule, f"{section} {field} is missing or shorter than {MIN_TEXT_LENGTH} characters", "block.json")
        for field in fields
        if not _meaningful(values.get(field))
    ]


def _meaningful(val: Any) -> bool:
    """A text, or a non-empty list of texts, each long enough to say something."""
    if isinstance(val, list):
        return bool(val) and all(_meaningful(item) for item in val)
    return isinstance(val, str) and len(" ".join(val.split())) >= MIN_TEXT_LENGTH


def _text_length(path: Path) -> int:
    if not path.is_file():
        return 0
    return len(path.read_text(encoding="utf-8-sig", errors="replace").strip())


def r09_ascii_filenames(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    out: list[Violation] = []
    for path in _walk(block_dir):
        if not path.name.isascii() or re.search(r"\s", path.name):
            rel = path.relative_to(block_dir).as_posix()
            out.append(Violation(block_dir.name, "R09", f"non-ASCII or whitespace filename {rel}", rel))
    return out


def r10_uses_existing(block_dir: Path, _schema: dict[str, Any], all_names: set[str]) -> list[Violation]:
    desc = _read_descriptor(block_dir) or {}
    uses = desc.get("uses", [])
    if not isinstance(uses, list):
        return [Violation(block_dir.name, "R10", "uses must be a list", "block.json")]
    out: list[Violation] = []
    for used in uses:
        if isinstance(used, str) and used == block_dir.name:
            out.append(Violation(block_dir.name, "R10", "uses references the block itself", "block.json"))
        elif not isinstance(used, str) or used not in all_names:
            out.append(Violation(block_dir.name, "R10", f"uses references unknown block {used!r}", "block.json"))
    return out


def r11_hexagonal_boundaries(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    """Inner layers import only what LAYER_MAY_IMPORT grants; the domain performs no I/O; the root re-exports no layer."""
    pkg = block_dir.name
    out = _root_reexport_violations(block_dir)
    constants = _package_root_constants(block_dir / pkg)
    for py_file in _iter_python_files(block_dir / pkg):
        rel = py_file.relative_to(block_dir).as_posix()
        package = tuple(rel.split("/")[:-1])
        layer = package[1] if len(package) > 1 else None
        tree = parse_source(py_file)
        if layer not in LAYER_MAY_IMPORT or tree is None:
            continue
        for ref in resolve_imports(tree, package):
            for target in _forbidden_targets(ref, layer, block_dir / pkg, constants):
                out.append(Violation(pkg, "R11", f"{rel}:{ref.line} {layer} imports forbidden layer {target}", rel, ref.line))
        if layer == "domain":
            for line, called in builtin_calls(tree, DOMAIN_FORBIDDEN_BUILTINS):
                out.append(Violation(pkg, "R11", f"{rel}:{line} domain calls {called}(), which performs I/O", rel, line))
    return out


def _root_reexport_violations(block_dir: Path) -> list[Violation]:
    """The package root is importable by every layer, so it may not import the outer layers."""
    pkg = block_dir.name
    out: list[Violation] = []
    for init in sorted(p for p in (block_dir / pkg).glob("__init__.py*") if p.suffix in PYTHON_SUFFIXES):
        tree = parse_source(init)
        rel = init.relative_to(block_dir).as_posix()
        for ref in resolve_imports(tree, (pkg,)) if tree is not None else []:
            parts = ref.module.split(".")
            targets = (parts[1:2] or list(ref.names)) if parts[0] == pkg else []
            for target in targets:
                if target in ROOT_MAY_NOT_IMPORT or target == STAR:
                    detail = f"{rel}:{ref.line} package root imports layer {target}, which re-exports it to the inner layers"
                    out.append(Violation(pkg, "R11", detail, rel, ref.line))
    return out


def _package_root_constants(package_dir: Path) -> set[str]:
    tree = parse_source(package_dir / "__init__.py") if (package_dir / "__init__.py").is_file() else None
    return root_constants(tree) if tree is not None else set()


def _forbidden_targets(ref: ImportRef, layer: str, package_dir: Path, constants: set[str]) -> list[str]:
    parts = ref.module.split(".")
    if ref.binds == package_dir.name:
        return [f"{ref.binds} (binding the package root reaches every layer)"]
    if parts[0] != package_dir.name:
        return _domain_io_modules(ref) if layer == "domain" else []
    if parts[1:2]:
        return [t for t in parts[1:2] if t not in LAYER_MAY_IMPORT[layer]]
    return [_root_name_label(package_dir, n) for n in ref.names if n not in LAYER_MAY_IMPORT[layer] and n not in constants]


def _root_name_label(package_dir: Path, name: str) -> str:
    if name == STAR or _is_package_member(package_dir, name):
        return name
    return f"{name} (only plain constants may be imported from the package root)"


def _domain_io_modules(ref: ImportRef) -> list[str]:
    parts = ref.module.split(".")
    if parts[0] in DOMAIN_FORBIDDEN_STDLIB:
        return [parts[0]]
    imported = {ref.module, ".".join(parts[:2]), *(f"{ref.module}.{name}" for name in ref.names)}
    return sorted(imported & DOMAIN_FORBIDDEN_SUBMODULES)


def _is_package_member(package_dir: Path, name: str) -> bool:
    return (package_dir / name).is_dir() or any((package_dir / f"{name}{suffix}").is_file() for suffix in PYTHON_SUFFIXES)


class DocOutline(NamedTuple):
    headings: list[str]
    code_blocks: int
    has_text: bool


def r12_bilingual_golden_path_docs(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    name = block_dir.name
    outlines = {fname: _doc_outline(block_dir / fname) for pair in BILINGUAL_DOCS for fname in pair}
    present = {fname: outline for fname, outline in outlines.items() if outline is not None}
    out = [Violation(name, "R12", f"{fname} is empty", fname) for fname, outline in present.items() if not outline.has_text]
    for fname, sections in (("README.md", REQUIRED_README_SECTIONS_EN), ("README.pt-BR.md", REQUIRED_README_SECTIONS_PT)):
        if fname not in present:
            continue
        for sec in sections:
            if not any(sec in heading for heading in present[fname].headings):
                out.append(Violation(name, "R12", f"{fname} missing required Golden Path section heading {sec}", fname))
    for english, portuguese in BILINGUAL_DOCS:
        if english in present and portuguese in present:
            out.extend(_parity_violations(name, english, present[english], portuguese, present[portuguese]))
    return out


def _doc_outline(path: Path) -> DocOutline | None:
    """Headings outside code fences and the number of fenced code blocks of a Markdown file; None when absent."""
    if not path.is_file():
        return None
    headings: list[str] = []
    code_blocks = 0
    in_fence = False
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    for line in text.splitlines():
        if line.lstrip().startswith(FENCE_MARKERS):
            in_fence = not in_fence
            code_blocks += in_fence
        elif not in_fence and (match := HEADING_RE.match(line)):
            headings.append(match.group(1))
    return DocOutline(headings, code_blocks, bool(text.strip()))


def _parity_violations(block: str, english: str, en: DocOutline, portuguese: str, pt: DocOutline) -> list[Violation]:
    if not (en.has_text and pt.has_text):
        return []
    counts = (("headings", len(en.headings), len(pt.headings)), ("code blocks", en.code_blocks, pt.code_blocks))
    return [
        Violation(block, "R12", f"{english} has {en_count} {label} but {portuguese} has {pt_count}", portuguese)
        for label, en_count, pt_count in counts
        if en_count != pt_count
    ]


def r13_examples_valid_json(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    examples_dir = block_dir / "examples"
    if not examples_dir.is_dir():
        return [Violation(block_dir.name, "R13", "missing examples/ directory")]
    json_files = list(examples_dir.rglob("*.json"))
    if not json_files:
        return [Violation(block_dir.name, "R13", "examples/ contains no JSON examples")]
    config_schema = _config_schema(block_dir)
    out: list[Violation] = []
    for jf in sorted(json_files):
        rel = jf.relative_to(block_dir).as_posix()
        try:
            example = _load_json(jf)
        except (OSError, ValueError) as exc:
            out.append(Violation(block_dir.name, "R13", f"invalid JSON example {rel} ({type(exc).__name__})", rel))
            continue
        if config_schema is not None and jf.parent == examples_dir:
            for message in jsonschema.validate(example, config_schema):
                out.append(Violation(block_dir.name, "R13", f"{rel} violates the config schema at {message}", rel))
    return out


def _config_schema(block_dir: Path) -> Any | None:
    """The schema declared in ``configuration.schema``; None when absent or unreadable (R05 reports the latter)."""
    configuration = (_read_descriptor(block_dir) or {}).get("configuration")
    rel_path = configuration.get("schema") if isinstance(configuration, dict) else None
    if rel_path is None or _check_json_path(block_dir, rel_path):
        return None
    return _load_json(block_dir / rel_path)


def r14_terraform_customization_standard(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    tf_dir = block_dir / "terraform"
    if not tf_dir.is_dir():
        return []
    name = block_dir.name
    out: list[Violation] = []
    for req in REQUIRED_TERRAFORM_FILES:
        problem = _file_problem(tf_dir / req)
        if problem:
            out.append(Violation(name, "R14", f"{problem} terraform/{req}", f"terraform/{req}"))
    vars_file = tf_dir / "variables.tf"
    if vars_file.is_file():
        content = vars_file.read_text(encoding="utf-8-sig", errors="replace")
        for variable in REQUIRED_TERRAFORM_VARIABLES:
            if not hcl.declares_variable(content, variable):
                detail = f'terraform/variables.tf missing variable "{variable}"'
                out.append(Violation(name, "R14", detail, "terraform/variables.tf"))
    if not any(_text_length(p) for p in (tf_dir / "tests").glob("*.tftest.hcl")):
        out.append(Violation(name, "R14", "terraform/tests/ has no *.tftest.hcl test file", "terraform/tests"))
    return out


def r15_english_ascii_source(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    out: list[Violation] = []
    for py_file in _iter_python_files(block_dir):
        text = py_file.read_text(encoding="utf-8-sig", errors="replace")
        if text.isascii():
            continue
        rel = py_file.relative_to(block_dir)
        lines = _non_ascii_code_lines(text) if rel.parts[0] == "tests" else _non_ascii_lines(text)
        detail = f"non-ASCII character found in Python source {rel.as_posix()}"
        out.extend(Violation(block_dir.name, "R15", detail, rel.as_posix(), line) for line in lines)
    return out


def _non_ascii_lines(text: str) -> list[int]:
    return [number for number, line in enumerate(text.splitlines(), 1) if not line.isascii()]


def _non_ascii_code_lines(text: str) -> list[int]:
    """Lines with non-ASCII outside string literals; every non-ASCII line when the file cannot be tokenized."""
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError):
        return _non_ascii_lines(text)
    return sorted({tok.start[0] for tok in tokens if tok.type not in STRING_TOKEN_TYPES and not tok.string.isascii()})


def r16_bilingual_descriptor_i18n(block_dir: Path, _schema: dict[str, Any], _names: set[str]) -> list[Violation]:
    desc = _read_descriptor(block_dir)
    if desc is None:
        return []
    i18n = desc.get("i18n")
    pt = i18n.get("pt-BR") if isinstance(i18n, dict) else None
    if not isinstance(pt, dict):
        return [Violation(block_dir.name, "R16", "block.json missing i18n.pt-BR section", "block.json")]
    out: list[Violation] = []
    for field in (*TRANSLATED_FIELDS, "keywords"):
        if not _non_empty(pt.get(field)):
            out.append(Violation(block_dir.name, "R16", f"block.json i18n.pt-BR missing {field}", "block.json"))
        elif field in TRANSLATED_FIELDS and _same_text(pt[field], desc.get(field)):
            detail = f"block.json i18n.pt-BR {field} is the same as the English {field}"
            out.append(Violation(block_dir.name, "R16", detail, "block.json"))
    return out


def _same_text(left: Any, right: Any) -> bool:
    return isinstance(left, str) and isinstance(right, str) and left.strip().casefold() == right.strip().casefold()


RULES = [
    r01_structure,
    r02_descriptor,
    r03_name,
    r04_version,
    r05_contract_paths,
    r06_block_isolation,
    r07_portability_exception,
    r08_failure_modes,
    r09_ascii_filenames,
    r10_uses_existing,
    r11_hexagonal_boundaries,
    r12_bilingual_golden_path_docs,
    r13_examples_valid_json,
    r14_terraform_customization_standard,
    r15_english_ascii_source,
    r16_bilingual_descriptor_i18n,
]


def rule_id(rule: Any) -> str:
    """The R01..R16 identifier of a rule function."""
    return rule.__name__[:3].upper()


def _load_bundled_schema() -> dict[str, Any]:
    """The descriptor schema R02 applies: the verifier's own copy, which no block can edit."""
    try:
        data = _load_json(BUNDLED_SCHEMA_PATH)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read the bundled block.schema.json ({type(exc).__name__})") from exc
    if not isinstance(data, dict):
        raise ValueError("invalid bundled block.schema.json")
    return data


def load_block_schema(blocks_dir: Path) -> dict[str, Any]:
    """The descriptor schema of the catalog block when it exists, else the copy bundled with the verifier."""
    catalog_schema = blocks_dir / SCHEMA_REL_PATH
    path = catalog_schema if catalog_schema.is_file() else BUNDLED_SCHEMA_PATH
    try:
        data = _load_json(path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {SCHEMA_REL_PATH} ({type(exc).__name__})") from exc
    if not isinstance(data, dict):
        raise ValueError("invalid block.schema.json")
    return data


def _load_json(path: Path) -> Any:
    """The parsed document; ValueError when it is not JSON or is nested deeper than the decoder can follow."""
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except RecursionError as exc:
        raise ValueError(f"{path.name} is nested too deeply") from exc


def _read_descriptor(block_dir: Path) -> dict[str, Any] | None:
    try:
        val = _load_json(block_dir / "block.json")
        return val if isinstance(val, dict) else None
    except (OSError, ValueError):
        return None


def _non_empty(val: Any) -> bool:
    if isinstance(val, list):
        return bool(val) and all(_non_empty(item) for item in val)
    return isinstance(val, str) and bool(val.strip())


def _check_json_path(block_dir: Path, rel_path: Any) -> str | None:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return f"invalid path {rel_path!r}"
    target = (block_dir / rel_path).resolve()
    if not target.is_relative_to(block_dir.resolve()) or not target.is_file():
        return f"missing contract file {rel_path!r}"
    try:
        _load_json(target)
    except (OSError, ValueError):
        return f"unreadable JSON file {rel_path!r}"
    return None


def _walk(root: Path, skip: set[str] = IGNORED_DIRS):
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in skip)
        for name in [*dirs, *sorted(files)]:
            yield Path(current, name)


def _iter_python_files(root: Path):
    if not root.is_dir():
        return
    for path in _walk(root, NON_SOURCE_DIRS):
        if path.is_file() and path.suffix in PYTHON_SUFFIXES:
            yield path
