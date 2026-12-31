"""Tests that `bb up` never leaves orphan processes: children die with the parent, however it ends."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from bb.__main__ import main

REPO_ROOT = Path(__file__).resolve().parents[2]
IS_WINDOWS = os.name == "nt"
HARD_KILL_SUPPORTED = IS_WINDOWS or sys.platform.startswith("linux")
STOP_DEADLINE_SECONDS = 15


class RunningStack:
    """`python -m bb up` started as a real process, with the urls and the workdir it announced."""

    def __init__(self, product_dir: Path) -> None:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0
        self.process = subprocess.Popen(
            [sys.executable, "-m", "bb", "up", "--dir", str(product_dir), "--free-ports"],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        self.announced = self._read_until_ready()

    def _read_until_ready(self) -> dict[str, str]:
        announced: dict[str, str] = {}
        assert self.process.stdout is not None
        for line in self.process.stdout:
            if line.startswith("All ready"):
                return announced
            name, _, value = line.strip().partition(" ")
            announced[name] = value.strip()
        raise AssertionError(f"stack exited before becoming ready: {announced}")

    @property
    def ports(self) -> list[int]:
        return [urlsplit(url).port for name, url in self.announced.items() if name != "workdir"]

    @property
    def workdir(self) -> Path:
        return Path(self.announced["workdir"])

    def interrupt(self) -> None:
        if IS_WINDOWS:
            self.process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            self.process.terminate()

    def dispose(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        assert self.process.stdout is not None
        self.process.stdout.close()


def _listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _ports_still_open(ports: list[int]) -> list[int]:
    deadline = time.monotonic() + STOP_DEADLINE_SECONDS
    remaining = ports
    while remaining and time.monotonic() < deadline:
        remaining = [port for port in remaining if _listening(port)]
        if remaining:
            time.sleep(0.2)
    return remaining


class TestUpLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.product_dir = Path(tmp.name) / "billing"
        self.assertEqual(main(["init-product", "billing", "--dir", str(self.product_dir)]), 0)

    def _start(self) -> RunningStack:
        stack = RunningStack(self.product_dir)
        self.addCleanup(stack.dispose)
        self.assertEqual(len(stack.ports), 7, stack.announced)
        self.assertTrue(all(_listening(port) for port in stack.ports))
        return stack

    @unittest.skipUnless(HARD_KILL_SUPPORTED, "no parent-death hook on this platform")
    def test_killing_the_parent_leaves_no_child_alive(self) -> None:
        stack = self._start()
        stack.process.kill()
        stack.process.wait()
        self.assertEqual(_ports_still_open(stack.ports), [])

    def test_a_termination_request_stops_every_child_and_removes_the_temp_dir(self) -> None:
        stack = self._start()
        self.assertTrue(stack.workdir.is_dir())
        stack.interrupt()
        self.assertEqual(stack.process.wait(timeout=STOP_DEADLINE_SECONDS), 0)
        self.assertEqual(_ports_still_open(stack.ports), [])
        self.assertFalse(stack.workdir.exists())


if __name__ == "__main__":
    unittest.main()
