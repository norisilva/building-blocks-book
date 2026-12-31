"""`bb tf-check`: format, validate and test every Terraform directory without writing in the source tree."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

LOCK_FILE = ".terraform.lock.hcl"
FMT_ROOTS = ("blocks", "infra")
TEMP_VARS = ("TMP", "TEMP", "TMPDIR")
INIT_ARGS = ["init", "-backend=false", "-input=false"]
WINGET_TERRAFORM = (
    "Microsoft/WinGet/Packages/Hashicorp.Terraform_Microsoft.Winget.Source_8wekyb3d8bbwe/terraform.exe"
)

Runner = Callable[..., object]


@dataclass(frozen=True)
class TerraformDir:
    path: Path
    tests_required: bool

    def has_tests(self) -> bool:
        return any(self.path.glob("*.tftest.hcl")) or any(self.path.glob("tests/*.tftest.hcl"))


def find_terraform(environ: Mapping[str, str], which: Callable[[str], str | None] = shutil.which) -> str | None:
    """TF_CMD wins, then PATH, then the WinGet install location on Windows."""
    explicit = environ.get("TF_CMD") or which("terraform")
    if explicit:
        return explicit
    candidate = Path(environ.get("LOCALAPPDATA", "")) / WINGET_TERRAFORM
    return str(candidate) if candidate.is_file() else None


def terraform_dirs(root: Path) -> list[TerraformDir]:
    modules = [TerraformDir(path, tests_required=True) for path in sorted((root / "blocks").glob("*/terraform"))]
    examples = [
        TerraformDir(path, tests_required=False)
        for path in sorted((root / "infra" / "examples").glob("*"))
        if any(path.glob("*.tf"))
    ]
    return modules + examples


def run_tf_check(
    root: Path,
    tf_bin: str,
    runner: Runner = subprocess.run,
    out: Callable[[str], None] = print,
    environ: Mapping[str, str] | None = None,
) -> int:
    base_env = dict(os.environ if environ is None else environ)
    targets = terraform_dirs(root)
    if not targets:
        out(f"tf-check: no terraform module found under {root / 'blocks'}")
        return 1
    with tempfile.TemporaryDirectory(prefix="bb-tf-check-") as scratch:
        # Terraform unpacks providers in its temp dir and leaves them there; keep that inside what is removed here.
        base_env.update(dict.fromkeys(TEMP_VARS, _made(Path(scratch) / "tmp")))
        failures = _check_format(root, tf_bin, runner, base_env, out)
        base_env.setdefault("TF_PLUGIN_CACHE_DIR", _made(Path(scratch) / "plugin-cache"))
        for index, target in enumerate(targets):
            env = dict(base_env, TF_DATA_DIR=_made(Path(scratch) / f"data-{index}"))
            failures += _check_dir(root, target, tf_bin, runner, env, out)
    out(f"tf-check: {len(targets)} terraform directories, {failures} failed")
    return 1 if failures else 0


def _made(directory: Path) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    return str(directory)


def _check_format(root: Path, tf_bin: str, runner: Runner, env: dict[str, str], out: Callable[[str], None]) -> int:
    failures = 0
    for name in FMT_ROOTS:
        result = runner([tf_bin, "fmt", "-check", "-recursive", str(root / name)], cwd=str(root), env=env)
        if result.returncode != 0:
            out(f"FAILED {name}: fmt -check")
            failures += 1
    return failures


def _check_dir(
    root: Path, target: TerraformDir, tf_bin: str, runner: Runner, env: dict[str, str], out: Callable[[str], None]
) -> int:
    label = target.path.relative_to(root).as_posix()
    has_tests = target.has_tests()
    if target.tests_required and not has_tests:
        out(f"FAILED {label}: no terraform tests (*.tftest.hcl) found")
        return 1
    steps = [INIT_ARGS, ["validate"]] + ([["test"]] if has_tests else [])
    lock_existed = (target.path / LOCK_FILE).exists()
    try:
        for args in steps:
            out(f"{label}: terraform {args[0]}")
            if runner([tf_bin, *args], cwd=str(target.path), env=env).returncode != 0:
                out(f"FAILED {label}: {args[0]}")
                return 1
    finally:
        if not lock_existed:
            (target.path / LOCK_FILE).unlink(missing_ok=True)
    return 0
