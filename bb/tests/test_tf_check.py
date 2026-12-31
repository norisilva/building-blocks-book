"""Tests of `bb tf-check`: which terraform commands run, where, and that the source tree stays clean."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bb import tfcheck

TF = "terraform-under-test"


def _make_repo(root: Path, modules: tuple[str, ...] = ("alpha", "beta"), with_tests: bool = True) -> None:
    for name in modules:
        module = root / "blocks" / name / "terraform"
        (module / "tests").mkdir(parents=True)
        (module / "main.tf").write_text("# module\n", encoding="utf-8")
        if with_tests:
            (module / "tests" / "defaults.tftest.hcl").write_text("# test\n", encoding="utf-8")
    example = root / "infra" / "examples" / "full-stack"
    example.mkdir(parents=True)
    (example / "main.tf").write_text("# example\n", encoding="utf-8")


class RecordingRunner:
    """Stands in for subprocess.run; fails the commands selected by `fail_when`."""

    def __init__(self, fail_when=lambda cmd, cwd: False, writes_lock_file: bool = False) -> None:
        self.calls: list[SimpleNamespace] = []
        self._fail_when = fail_when
        self._writes_lock_file = writes_lock_file

    def __call__(self, cmd, cwd, env):
        data_dir = Path(env["TF_DATA_DIR"]) if "TF_DATA_DIR" in env else None
        self.calls.append(SimpleNamespace(args=cmd[1:], cwd=Path(cwd), env=env, data_dir_existed=bool(data_dir and data_dir.is_dir())))
        if self._writes_lock_file and cmd[1] == "init":
            (Path(cwd) / tfcheck.LOCK_FILE).write_text("# lock\n", encoding="utf-8")
        return SimpleNamespace(returncode=1 if self._fail_when(cmd, Path(cwd)) else 0)

    def commands_in(self, directory: Path) -> list[str]:
        return [call.args[0] for call in self.calls if call.cwd == directory and call.args[0] != "fmt"]


class TestTfCheckPlan(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lines: list[str] = []

    def _run(self, runner: RecordingRunner) -> int:
        return tfcheck.run_tf_check(self.root, TF, runner=runner, out=self.lines.append)

    def test_fmt_check_covers_blocks_and_infra(self) -> None:
        _make_repo(self.root)
        runner = RecordingRunner()
        self.assertEqual(self._run(runner), 0)
        fmt_targets = [call.args[-1] for call in runner.calls if call.args[0] == "fmt"]
        self.assertEqual(fmt_targets, [str(self.root / "blocks"), str(self.root / "infra")])
        for call in runner.calls:
            if call.args[0] == "fmt":
                self.assertEqual(call.args[:3], ["fmt", "-check", "-recursive"])

    def test_each_module_gets_init_validate_and_test(self) -> None:
        _make_repo(self.root)
        runner = RecordingRunner()
        self.assertEqual(self._run(runner), 0)
        for name in ("alpha", "beta"):
            self.assertEqual(runner.commands_in(self.root / "blocks" / name / "terraform"), ["init", "validate", "test"])

    def test_init_does_not_touch_a_backend_or_prompt(self) -> None:
        _make_repo(self.root)
        runner = RecordingRunner()
        self._run(runner)
        inits = [call.args for call in runner.calls if call.args[0] == "init"]
        self.assertEqual(len(inits), 3)
        for args in inits:
            self.assertEqual(args, ["init", "-backend=false", "-input=false"])

    def test_example_is_validated(self) -> None:
        _make_repo(self.root)
        runner = RecordingRunner()
        self._run(runner)
        self.assertEqual(runner.commands_in(self.root / "infra" / "examples" / "full-stack"), ["init", "validate"])

    def test_example_with_tests_is_also_tested(self) -> None:
        _make_repo(self.root)
        example = self.root / "infra" / "examples" / "full-stack"
        (example / "tests").mkdir()
        (example / "tests" / "compose.tftest.hcl").write_text("# test\n", encoding="utf-8")
        runner = RecordingRunner()
        self._run(runner)
        self.assertEqual(runner.commands_in(example), ["init", "validate", "test"])

    def test_module_without_tests_fails(self) -> None:
        _make_repo(self.root, modules=("alpha",), with_tests=False)
        runner = RecordingRunner()
        self.assertEqual(self._run(runner), 1)
        self.assertTrue(any("no terraform tests" in line and "alpha" in line for line in self.lines), self.lines)

    def test_no_module_found_fails(self) -> None:
        (self.root / "blocks").mkdir()
        (self.root / "infra").mkdir()
        self.assertEqual(self._run(RecordingRunner()), 1)
        self.assertTrue(any("no terraform module" in line for line in self.lines), self.lines)


class TestTfCheckFailures(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        _make_repo(self.root)
        self.lines: list[str] = []

    def _run(self, runner: RecordingRunner) -> int:
        return tfcheck.run_tf_check(self.root, TF, runner=runner, out=self.lines.append)

    def test_fmt_failure_in_infra_fails_the_check(self) -> None:
        runner = RecordingRunner(lambda cmd, cwd: cmd[1] == "fmt" and cmd[-1].endswith("infra"))
        self.assertEqual(self._run(runner), 1)

    def test_failing_terraform_test_fails_the_check_and_names_the_module(self) -> None:
        runner = RecordingRunner(lambda cmd, cwd: cmd[1] == "test" and cwd.parent.name == "alpha")
        self.assertEqual(self._run(runner), 1)
        summary = self.lines[-1]
        self.assertIn("1 failed", summary)
        self.assertTrue(any("FAILED" in line and "alpha" in line and "test" in line for line in self.lines), self.lines)

    def test_a_failing_module_does_not_hide_the_others(self) -> None:
        runner = RecordingRunner(lambda cmd, cwd: cmd[1] == "init" and cwd.parent.name == "alpha")
        self.assertEqual(self._run(runner), 1)
        self.assertEqual(runner.commands_in(self.root / "blocks" / "alpha" / "terraform"), ["init"])
        self.assertEqual(runner.commands_in(self.root / "blocks" / "beta" / "terraform"), ["init", "validate", "test"])

    def test_success_summary_counts_directories(self) -> None:
        self.assertEqual(self._run(RecordingRunner()), 0)
        self.assertIn("3 terraform directories", self.lines[-1])
        self.assertIn("0 failed", self.lines[-1])


class TestTfCheckLeavesTheTreeClean(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        _make_repo(self.root)

    def _snapshot(self) -> set[str]:
        return {str(path.relative_to(self.root)) for path in self.root.rglob("*")}

    def test_data_dir_is_outside_the_tree_distinct_per_directory_and_removed(self) -> None:
        runner = RecordingRunner()
        tfcheck.run_tf_check(self.root, TF, runner=runner, out=lambda _line: None)
        by_dir: dict[Path, set[str]] = {}
        for call in runner.calls:
            if call.args[0] == "fmt":
                continue
            data_dir = Path(call.env["TF_DATA_DIR"])
            self.assertNotIn(self.root, data_dir.parents)
            self.assertTrue(call.data_dir_existed)
            self.assertFalse(data_dir.exists(), "temporary data dir must be removed after the run")
            by_dir.setdefault(call.cwd, set()).add(str(data_dir))
        self.assertEqual(len(by_dir), 3)
        self.assertTrue(all(len(dirs) == 1 for dirs in by_dir.values()))
        self.assertEqual(len(set().union(*by_dir.values())), 3)

    def test_new_lock_files_are_removed(self) -> None:
        before = self._snapshot()
        tfcheck.run_tf_check(self.root, TF, runner=RecordingRunner(writes_lock_file=True), out=lambda _line: None)
        self.assertEqual(self._snapshot(), before)

    def test_new_lock_files_are_removed_even_when_a_step_fails(self) -> None:
        before = self._snapshot()
        runner = RecordingRunner(lambda cmd, cwd: cmd[1] == "validate", writes_lock_file=True)
        tfcheck.run_tf_check(self.root, TF, runner=runner, out=lambda _line: None)
        self.assertEqual(self._snapshot(), before)

    def test_existing_lock_file_is_kept(self) -> None:
        lock = self.root / "blocks" / "alpha" / "terraform" / tfcheck.LOCK_FILE
        lock.write_text("# committed\n", encoding="utf-8")
        tfcheck.run_tf_check(self.root, TF, runner=RecordingRunner(writes_lock_file=True), out=lambda _line: None)
        self.assertTrue(lock.is_file())

    def test_provider_cache_is_shared_and_a_user_cache_is_respected(self) -> None:
        runner = RecordingRunner()
        tfcheck.run_tf_check(self.root, TF, runner=runner, out=lambda _line: None, environ={"PATH": "x"})
        caches = {call.env["TF_PLUGIN_CACHE_DIR"] for call in runner.calls if call.args[0] != "fmt"}
        self.assertEqual(len(caches), 1)
        runner = RecordingRunner()
        tfcheck.run_tf_check(
            self.root, TF, runner=runner, out=lambda _line: None, environ={"TF_PLUGIN_CACHE_DIR": "user-cache"}
        )
        self.assertEqual({call.env["TF_PLUGIN_CACHE_DIR"] for call in runner.calls if call.args[0] != "fmt"}, {"user-cache"})


class TestFindTerraform(unittest.TestCase):
    def test_tf_cmd_wins(self) -> None:
        self.assertEqual(tfcheck.find_terraform({"TF_CMD": "my-tofu"}, which=lambda _name: "from-path"), "my-tofu")

    def test_falls_back_to_path(self) -> None:
        self.assertEqual(tfcheck.find_terraform({}, which=lambda _name: "from-path"), "from-path")

    def test_missing_binary_is_none(self) -> None:
        self.assertIsNone(tfcheck.find_terraform({"LOCALAPPDATA": os.devnull}, which=lambda _name: None))


if __name__ == "__main__":
    unittest.main()
