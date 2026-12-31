"""Tests for the product Golden Path: init-product, validate, up --dir and a real stack start."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from bb.__main__ import build_up_args, main
from runtime.environment import LocalEnvironment, http_json, output_topics

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_FILES = ("ingestion.json", "distributor.json", "communication.json")
PRODUCT_FILES = ("__init__.py", "__main__.py", "server.py", "decision.py")


def _bb(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "bb", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _read_audit(transport_url: str, topic: str, timeout_seconds: float) -> list[dict]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        resp = http_json(
            "POST",
            f"{transport_url}/v1/topics/{topic}/subscriptions/audit/reads",
            {"max": 10, "wait_seconds": 0.2},
        )
        if resp["messages"]:
            return [message["event"] for message in resp["messages"]]
        time.sleep(0.1)
    return []


class TestInitProduct(unittest.TestCase):
    def test_generates_product_package_and_all_three_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            res = _bb("init-product", "billing", "--dir", str(target))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            for name in CONFIG_FILES:
                self.assertTrue((target / "config" / name).is_file(), name)
            for name in PRODUCT_FILES:
                self.assertTrue((target / "product" / name).is_file(), name)
            self.assertFalse(list(target.rglob("__pycache__")))

    def test_generated_configs_pass_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            self.assertEqual(_bb("init-product", "billing", "--dir", str(target)).returncode, 0)
            res = _bb("validate", str(target / "config"))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            for name in CONFIG_FILES:
                self.assertIn(f"{name} valid", res.stdout)

    def test_refuses_to_overwrite_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            self.assertEqual(_bb("init-product", "billing", "--dir", str(target)).returncode, 0)
            decision = target / "product/decision.py"
            decision.write_text("# my work\n", encoding="utf-8")
            res = _bb("init-product", "billing", "--dir", str(target))
            self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
            self.assertIn("--force", res.stderr)
            self.assertNotIn("Traceback", res.stderr)
            self.assertEqual(decision.read_text(encoding="utf-8"), "# my work\n")

    def test_force_regenerates_an_existing_product(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            self.assertEqual(_bb("init-product", "billing", "--dir", str(target)).returncode, 0)
            decision = target / "product/decision.py"
            decision.write_text("# my work\n", encoding="utf-8")
            res = _bb("init-product", "billing", "--dir", str(target), "--force")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("def decide", decision.read_text(encoding="utf-8"))

    def test_rejects_invalid_product_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("Bad Name", "9lives", "a", "x" * 40, "dots.inside"):
                res = _bb("init-product", bad, "--dir", str(Path(tmp) / "p"))
                self.assertEqual(res.returncode, 2, bad)
                self.assertIn("Product name", res.stderr)
                self.assertFalse((Path(tmp) / "p").exists(), bad)


class TestUpCommand(unittest.TestCase):
    def test_up_dir_runs_the_given_product_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            self.assertEqual(main(["init-product", "billing", "--dir", str(target)]), 0)
            cmd = build_up_args(str(target), None, True, None)
            self.assertEqual(cmd[cmd.index("--dir") + 1], str(target.resolve()))
            self.assertIn("--free-ports", cmd)

    def test_up_rejects_a_directory_that_is_not_a_product(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = _bb("up", "--dir", tmp)
            self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
            self.assertIn("not a product directory", res.stderr)

    def test_up_without_dir_keeps_the_challenge_default(self) -> None:
        self.assertNotIn("--dir", build_up_args(None, None, False, None))


class TestGeneratedProductRuns(unittest.TestCase):
    def test_output_topics_come_from_the_product_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            self.assertEqual(main(["init-product", "billing", "--dir", str(target)]), 0)
            self.assertEqual(output_topics(target / "config"), ("billing.analytics", "billing.dispatches"))
        self.assertEqual(
            output_topics(REPO_ROOT / "challenge/skeleton/config"),
            ("accounting.entries", "analytics.events", "communications.dispatches"),
        )

    def test_init_validate_start_stack_health_ok_and_clean_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "billing"
            self.assertEqual(_bb("init-product", "billing", "--dir", str(target)).returncode, 0)
            self.assertEqual(_bb("validate", str(target / "config")).returncode, 0)
            with LocalEnvironment(target, free_ports=True) as env:
                workdir = env.workdir
                health = http_json("GET", env.urls["product"] + "/health")
                self.assertEqual(health["status"], "ok")
                self.assertTrue(health["ready"])
                transport = env.urls["local-transport"]
                event = {
                    "specversion": "1.0",
                    "id": "evt-1",
                    "source": "/tests/golden-path",
                    "type": "example.billing.requested.v1",
                    "time": "2026-01-01T00:00:00Z",
                    "datacontenttype": "application/json",
                    "data": {"id": "req-1", "email": "person@example.com"},
                }
                http_json("POST", f"{transport}/v1/topics/billing.requests/messages", event, "application/cloudevents+json")
                recorded = _read_audit(transport, "billing.analytics", 20)
                self.assertEqual([e["data"]["request_id"] for e in recorded], ["req-1"])
                self.assertEqual(recorded[0]["data"]["decision"], "accepted")
                self.assertEqual(env.crashed(), [])
            self.assertEqual(env.crashed(), [])
            assert workdir is not None
            self.assertFalse(workdir.exists())


if __name__ == "__main__":
    unittest.main()
