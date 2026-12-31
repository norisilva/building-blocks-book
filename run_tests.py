"""Discovers and runs every unittest suite of the repository.

Suites are found automatically: each folder under ``blocks/`` and ``tools/``,
plus ``bb``, ``runtime``, ``challenge`` and ``docs``. A suite without a ``tests`` folder,
or one that runs zero tests, fails the run.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUITE_PARENTS = ("blocks", "tools")
ROOT_LEVEL_SUITES = ("bb", "runtime", "challenge", "docs")
PACKAGES_TESTED_FROM_ROOT = ("bb", "runtime")
RAN_PATTERN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


@dataclass(frozen=True)
class Suite:
    name: str
    cwd: Path
    start_dir: str

    @property
    def tests_dir(self) -> Path:
        return self.cwd / self.start_dir


@dataclass(frozen=True)
class SuiteResult:
    name: str
    passed: bool
    tests: int
    reason: str = ""
    output: str = ""

    def summary(self) -> str:
        verdict = "ok" if self.passed else "FAILED"
        return f"{self.name} {verdict} ({self.reason or f'{self.tests} tests'})"


def discover_suites(root: Path = ROOT) -> list[Suite]:
    suites = []
    for parent in SUITE_PARENTS:
        for folder in _suite_folders(root / parent):
            suites.append(Suite(f"{parent}/{folder.name}", folder, "tests"))
    for name in ROOT_LEVEL_SUITES:
        if name in PACKAGES_TESTED_FROM_ROOT:
            suites.append(Suite(name, root, f"{name}/tests"))
        else:
            suites.append(Suite(name, root / name, "tests"))
    return suites


def _suite_folders(parent: Path) -> list[Path]:
    if not parent.is_dir():
        return []
    return sorted(
        child
        for child in parent.iterdir()
        if child.is_dir() and not child.name.startswith((".", "_"))
    )


def run_suite(suite: Suite) -> SuiteResult:
    if not suite.tests_dir.is_dir():
        return SuiteResult(suite.name, False, 0, reason="tests folder missing")
    res = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", suite.start_dir, "-t", "."],
        cwd=suite.cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = res.stdout + res.stderr
    match = RAN_PATTERN.search(output)
    tests = int(match.group(1)) if match else 0
    if tests == 0:
        return SuiteResult(suite.name, False, 0, reason="ran 0 tests", output=output)
    return SuiteResult(suite.name, res.returncode == 0, tests, output=output)


def main(root: Path = ROOT) -> int:
    results = []
    for suite in discover_suites(root):
        result = run_suite(suite)
        print(result.summary(), flush=True)
        if not result.passed and result.output:
            print(result.output, flush=True)
        results.append(result)
    failed = sum(1 for result in results if not result.passed)
    total = sum(result.tests for result in results)
    print(f"{len(results)} suites, {total} tests, {failed} failed")
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main())
