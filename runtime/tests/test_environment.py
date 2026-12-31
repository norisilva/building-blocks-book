"""Tests for LocalEnvironment: start and stop, port allocation and child failure reporting."""

from __future__ import annotations

import shutil
import socket
import tempfile
import unittest
import urllib.error
from pathlib import Path

from runtime import environment
from runtime.environment import PROCESS_ORDER, LocalEnvironment, deep_merge, http_json

REPO_ROOT = Path(__file__).resolve().parents[2]
SKELETON = REPO_ROOT / "challenge/skeleton"
CRASHING_MAIN = 'import sys\nsys.stderr.write("boom-marker: cannot start\\n")\nsys.exit(1)\n'


class TestHelpers(unittest.TestCase):
    def test_deep_merge_overrides_leaves_and_keeps_siblings(self) -> None:
        base = {"transport": {"url": "a", "max_deliveries": 5}, "polling": {"wait_seconds": 1}}
        merged = deep_merge(base, {"transport": {"url": "b"}})
        self.assertEqual(merged, {"transport": {"url": "b", "max_deliveries": 5}, "polling": {"wait_seconds": 1}})
        self.assertEqual(base["transport"]["url"], "a")

    def test_listening_port_is_read_only_from_the_listening_log_line(self) -> None:
        extract = environment._extract_listening_port
        self.assertEqual(extract('{"message": "listening", "port": 8123}'), 8123)
        self.assertIsNone(extract('{"message": "started", "port": 8123}'))
        self.assertIsNone(extract("not json"))
        self.assertIsNone(extract('["listening"]'))
        self.assertIsNone(extract('{"message": "listening", "port": true}'))
        self.assertIsNone(extract('{"message": "listening", "port": "8123"}'))


class TestMisuse(unittest.TestCase):
    def test_override_for_a_process_without_config_is_rejected(self) -> None:
        with self.assertRaisesRegex(environment.EnvironmentError, "idempotency does not use a JSON config"):
            LocalEnvironment(SKELETON, overrides={"idempotency": {}})

    def test_unknown_process_name_is_rejected(self) -> None:
        with self.assertRaisesRegex(environment.EnvironmentError, "Unknown process nope"):
            LocalEnvironment(SKELETON, overrides={"nope": {}})

    def test_external_transport_cannot_be_stopped_by_the_environment(self) -> None:
        env = LocalEnvironment(SKELETON, transport_url="http://127.0.0.1:1/")
        self.assertEqual(env.urls["local-transport"], "http://127.0.0.1:1")
        with self.assertRaisesRegex(environment.EnvironmentError, "External transport"):
            env.stop("local-transport")


class TestRunningStack(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.env = LocalEnvironment(SKELETON, free_ports=True)
        cls.env.__enter__()
        cls.addClassCleanup(cls.env.close)

    def test_every_process_gets_its_own_port_and_reports_ready(self) -> None:
        self.assertEqual(set(self.env.urls), set(PROCESS_ORDER))
        self.assertEqual(len(set(self.env.urls.values())), len(PROCESS_ORDER))
        for name, url in self.env.urls.items():
            self.assertTrue(http_json("GET", f"{url}/health")["ready"], name)
        self.assertEqual(self.env.crashed(), [])

    def test_source_tree_is_staged_in_a_temp_dir_not_edited_in_place(self) -> None:
        assert self.env.workdir is not None
        self.assertNotEqual(self.env.workdir.resolve(), SKELETON.resolve())
        self.assertTrue((self.env.workdir / "config/ingestion.json").is_file())

    def test_restart_keeps_the_same_port(self) -> None:
        url = self.env.urls["catalog"]
        self.env.stop("catalog")
        with self.assertRaises((urllib.error.URLError, OSError)):
            http_json("GET", f"{url}/health")
        self.env.start("catalog")
        self.assertEqual(self.env.urls["catalog"], url)
        self.assertTrue(http_json("GET", f"{url}/health")["ready"])

    def test_starting_a_running_process_twice_is_rejected(self) -> None:
        with self.assertRaisesRegex(environment.EnvironmentError, "already running"):
            self.env.start("idempotency")


class TestStopAndFailure(unittest.TestCase):
    def test_close_stops_every_process_and_removes_the_temp_dir(self) -> None:
        with LocalEnvironment(SKELETON, free_ports=True, deferred=("ingestion", "distributor", "communication")) as env:
            workdir, urls = env.workdir, dict(env.urls)
            self.assertNotIn("ingestion", urls)
        assert workdir is not None
        self.assertFalse(workdir.exists())
        for name, url in urls.items():
            with self.assertRaises((urllib.error.URLError, OSError), msg=name):
                http_json("GET", f"{url}/health")

    def test_child_that_fails_to_start_surfaces_its_log_tail_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken"
            shutil.copytree(SKELETON, broken, ignore=shutil.ignore_patterns("__pycache__"))
            (broken / "product/__main__.py").write_text(CRASHING_MAIN, encoding="utf-8")
            env = LocalEnvironment(broken, free_ports=True)
            with self.assertRaises(environment.EnvironmentError) as caught:
                env.__enter__()
            message = str(caught.exception)
            self.assertIn("product failed to announce port", message)
            self.assertIn("boom-marker: cannot start", message)
            self.assertEqual(env.crashed(), [])
            self.assertIsNone(env._tmp)

    def test_missing_product_directory_is_reported_without_leaking_processes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = LocalEnvironment(Path(tmp) / "nowhere", free_ports=True)
            with self.assertRaisesRegex(environment.EnvironmentError, "product directory"):
                env.__enter__()
            self.assertIsNone(env._tmp)

    def _failing_start(self, product_dir: Path, **options) -> str:
        env = LocalEnvironment(product_dir, free_ports=True, **options)
        with self.assertRaises(environment.EnvironmentError) as caught:
            env.__enter__()
        self.assertIsNone(env._tmp)
        self.assertEqual(env.crashed(), [])
        return str(caught.exception)

    def test_missing_decision_file_is_reported_before_anything_starts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for decision in (Path(tmp) / "absent.py", Path(tmp)):
                with self.subTest(decision=decision.name):
                    message = self._failing_start(SKELETON, decision_file=decision)
                    self.assertIn(f"decision file does not exist: {decision}", message)

    def test_unreachable_external_transport_is_reported(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{probe.getsockname()[1]}"
        message = self._failing_start(SKELETON, transport_url=url)
        self.assertIn(f"transport at {url} is unreachable", message)
        self.assertNotIn("\n", message)

    def test_unreadable_block_configuration_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken"
            shutil.copytree(SKELETON, broken, ignore=shutil.ignore_patterns("__pycache__"))
            for text in ("{not json", "[]"):
                with self.subTest(text=text):
                    (broken / "config/distributor.json").write_text(text, encoding="utf-8")
                    message = self._failing_start(broken, transport_url="http://127.0.0.1:9")
                    self.assertIn("distributor.json", message)
            (broken / "config/distributor.json").unlink()
            self.assertIn("distributor.json", self._failing_start(broken, transport_url="http://127.0.0.1:9"))


if __name__ == "__main__":
    unittest.main()
