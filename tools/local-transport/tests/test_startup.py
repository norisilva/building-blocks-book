"""Process start and stop: TRANSPORT_PORT parsing and Ctrl+Break on Windows."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from local_transport import __main__ as entry_point

ROOT = Path(__file__).resolve().parents[1]
WAIT_SECONDS = 15


class TestTransportPortParsing(unittest.TestCase):
    def test_a_port_that_is_not_a_plain_integer_in_range_exits_2_with_one_error_line(self) -> None:
        odd_ports = ("\u00b2", "9" * 5000, "\u0663", "-1", " 80", "80 ", "+80", "8_0", "65536", "", "http")
        for raw_port in odd_ports:
            with self.subTest(raw_port=raw_port[:12]), \
                    mock.patch.dict(os.environ, {"TRANSPORT_PORT": raw_port}), \
                    mock.patch.object(entry_point, "LocalTransportStore") as store, \
                    mock.patch.object(entry_point, "TransportServer", side_effect=AssertionError("served")), \
                    mock.patch.object(entry_point, "log_json") as log:
                self.assertEqual(entry_point.main(), entry_point.INVALID_CONFIG_EXIT)
                log.assert_called_once()
                self.assertEqual(log.call_args.args[0], "error")
                self.assertIn("TRANSPORT_PORT", log.call_args.args[1])
                store.assert_not_called()

    def test_an_odd_port_leaves_no_traceback_on_a_real_start(self) -> None:
        for raw_port in ("\u00b2", "9" * 5000):
            with self.subTest(raw_port=raw_port[:12]), tempfile.TemporaryDirectory() as data:
                env = {**os.environ, "TRANSPORT_PORT": raw_port, "TRANSPORT_DATA": data, "PYTHONUTF8": "1"}
                done = subprocess.run(
                    [sys.executable, "-m", "local_transport"], cwd=ROOT, env=env,
                    capture_output=True, text=True, encoding="utf-8", timeout=WAIT_SECONDS,
                )
                self.assertEqual(done.returncode, 2)
                self.assertNotIn("Traceback", done.stderr)
                lines = done.stderr.strip().splitlines()
                self.assertEqual(len(lines), 1)
                self.assertEqual(json.loads(lines[0])["level"], "error")


@unittest.skipUnless(sys.platform == "win32", "CTRL_BREAK_EVENT exists only on Windows")
class TestCtrlBreakOnWindows(unittest.TestCase):
    def test_ctrl_break_ends_the_process_with_exit_code_0(self) -> None:
        with tempfile.TemporaryDirectory() as data:
            env = {**os.environ, "TRANSPORT_PORT": "0", "TRANSPORT_DATA": data}
            process = subprocess.Popen(
                [sys.executable, "-m", "local_transport"], cwd=ROOT, env=env,
                stderr=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            try:
                port = json.loads(process.stderr.readline())["port"]
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                # An answer proves the serving loop runs, so the handlers are already installed.
                with opener.open(f"http://127.0.0.1:{port}/health", timeout=WAIT_SECONDS) as response:
                    self.assertEqual(response.status, 200)
                process.send_signal(signal.CTRL_BREAK_EVENT)
                self.assertEqual(process.wait(WAIT_SECONDS), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(WAIT_SECONDS)
                process.stderr.close()


if __name__ == "__main__":
    unittest.main()
