"""Scaffolding engine: copies the block template tree and fills in the block name and shape."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

NAME_RE = re.compile(r"^[a-z][a-z0-9]{1,30}$")
SHAPES = ("network-service", "event-driven-capability", "runtime-coupled-component")
TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / "block"
PACKAGE_PLACEHOLDER = "__NAME__"


def scaffold_block(name: str, shape: str, blocks_dir: Path) -> Path:
    if not NAME_RE.fullmatch(name):
        raise ValueError("Block name must be lowercase alphanumeric starting with a letter.")
    if shape not in SHAPES:
        raise ValueError(f"Shape must be one of {SHAPES}.")
    target = blocks_dir / name
    if target.exists():
        raise FileExistsError(f"Block directory already exists {target}")
    shutil.copytree(TEMPLATE_DIR, target, ignore=shutil.ignore_patterns("__pycache__"))
    (target / PACKAGE_PLACEHOLDER).rename(target / name)
    replacements = {"__NAME__": name, "__TITLE__": name.title(), "__ENV__": name.upper(), "__SHAPE__": shape}
    for path in target.rglob("*"):
        if path.is_file():
            _fill_placeholders(path, replacements)
    return target


def _fill_placeholders(path: Path, replacements: dict[str, str]) -> None:
    text = path.read_text(encoding="utf-8")
    for placeholder, value in replacements.items():
        text = text.replace(placeholder, value)
    path.write_text(text, encoding="utf-8", newline="\n")
