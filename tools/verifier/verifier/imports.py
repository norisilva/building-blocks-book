"""Static import analysis shared by the isolation (R06) and hexagonal boundary (R11) rules."""

from __future__ import annotations

import ast
import codecs
import tokenize
import warnings
from dataclasses import dataclass
from pathlib import Path

STAR = "*"
DYNAMIC_NAMES = frozenset({"__import__", "exec", "eval", "compile", "import_module", "__builtins__", "__loader__", "__spec__"})
DYNAMIC_ATTRIBUTES = frozenset({"import_module", "__import__"})
DYNAMIC_ATTRIBUTES_OF_BUILTINS = frozenset({"exec", "eval"})
LOADER_MODULES = frozenset({"importlib", "builtins", "pkgutil", "runpy", "zipimport", "imp", "pydoc"})
SOURCE_ENCODINGS = frozenset({"utf-8", "ascii", "iso8859-1"})
IMPORT_STATE_OF_SYS = frozenset({"modules", "meta_path", "path_hooks", "path_importer_cache"})


@dataclass(frozen=True)
class ImportRef:
    """One import statement resolved to an absolute dotted module path."""

    line: int
    module: str
    names: tuple[str, ...] = ()
    escapes_root: bool = False
    binds: str = ""
    """Dotted path of the module object an ``import`` statement binds to a local name."""


def parse_source(py_file: Path) -> ast.Module | None:
    """Return the syntax tree, or None when the file cannot be read or parsed."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(py_file.read_text(encoding="utf-8-sig"))
    except (OSError, SyntaxError, ValueError, RecursionError):
        return None


def source_encoding_problem(py_file: Path) -> str | None:
    """Why the declared source encoding is refused, or None.

    The tree is parsed as UTF-8; under another encoding cookie the interpreter could run a text the verifier never saw.
    """
    try:
        with py_file.open("rb") as handle:
            declared, _ = tokenize.detect_encoding(handle.readline)
        normalized = codecs.lookup(declared).name
    except (OSError, SyntaxError, LookupError, ValueError):
        return "declares a source encoding that cannot be read"
    if normalized in SOURCE_ENCODINGS or declared == "utf-8-sig":
        return None
    return f"declares the source encoding {declared}; only utf-8, ascii and latin-1 are verified"


def root_constants(tree: ast.Module) -> set[str]:
    """Names a module binds at top level to a literal constant and to nothing else."""
    constants: set[str] = set()
    rebound: set[str] = set()
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        names = {target.id for target in targets if isinstance(target, ast.Name)}
        literal = isinstance(getattr(node, "value", None), ast.Constant)
        (constants if literal else rebound).update(names)
    stored = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    imported = {(a.asname or a.name).split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    return {name for name in constants - rebound - imported if name in stored}


def builtin_calls(tree: ast.Module, names: frozenset[str]) -> list[tuple[int, str]]:
    """(line, name) of each direct call to one of the given builtin names."""
    calls = (node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name))
    return sorted((node.lineno, node.func.id) for node in calls if node.func.id in names)


def resolve_imports(tree: ast.Module, package: tuple[str, ...]) -> list[ImportRef]:
    """List every import of the tree; relative ones are resolved against ``package``."""
    found: list[ImportRef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(ImportRef(node.lineno, alias.name, binds=_bound_module(alias)) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.append(_resolve_from(node, package))
    return found


def _bound_module(alias: ast.alias) -> str:
    """``import a.b`` binds the root ``a``; ``import a.b as c`` binds ``a.b`` itself."""
    return alias.name if alias.asname else alias.name.split(".")[0]


def _resolve_from(node: ast.ImportFrom, package: tuple[str, ...]) -> ImportRef:
    names = tuple(alias.name for alias in node.names)
    if not node.level:
        return ImportRef(node.lineno, node.module or "", names)
    if node.level > len(package):
        return ImportRef(node.lineno, "." * node.level + (node.module or ""), names, escapes_root=True)
    base = package[: len(package) - node.level + 1]
    module = ".".join([*base, *((node.module or "").split(".") if node.module else [])])
    return ImportRef(node.lineno, module, names)


def dynamic_code_references(tree: ast.Module) -> list[tuple[int, str]]:
    """List references to dynamic import or code execution facilities, called or not.

    Importing a module of the import machinery counts, whatever is done with it afterwards.
    """
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in DYNAMIC_NAMES:
            found.append((node.lineno, node.id))
        elif isinstance(node, ast.Attribute) and _is_dynamic_attribute(node):
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names if _root(alias.name) in LOADER_MODULES)
        elif isinstance(node, ast.ImportFrom) and not node.level and _root(node.module or "") in LOADER_MODULES:
            found.append((node.lineno, node.module or ""))
    return found


def import_state_references(tree: ast.Module) -> list[tuple[int, str]]:
    """List uses of the interpreter import state kept in ``sys`` (loaded modules, finders, hooks)."""
    found: list[tuple[int, str]] = []
    sys_names = _names_bound_to_sys(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in IMPORT_STATE_OF_SYS:
            if isinstance(node.value, ast.Name) and node.value.id in sys_names:
                found.append((node.lineno, f"sys.{node.attr}"))
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module == "sys":
            hidden = (alias.name for alias in node.names if alias.name == STAR or alias.name in IMPORT_STATE_OF_SYS)
            found.extend((node.lineno, f"sys.{name}") for name in hidden)
    return found


def _names_bound_to_sys(tree: ast.Module) -> set[str]:
    imports = (node for node in ast.walk(tree) if isinstance(node, ast.Import))
    return {alias.asname or alias.name for node in imports for alias in node.names if alias.name == "sys"}


def _root(module: str) -> str:
    return module.split(".")[0]


def _is_dynamic_attribute(node: ast.Attribute) -> bool:
    if node.attr in DYNAMIC_ATTRIBUTES:
        return True
    owner = node.value
    return node.attr in DYNAMIC_ATTRIBUTES_OF_BUILTINS and isinstance(owner, ast.Name) and owner.id in {"builtins", "__builtins__"}
