"""SIGTERM must trigger the same clean stop as Ctrl+C (KeyboardInterrupt)."""

from __future__ import annotations

import signal
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from catalog import __main__ as entry

INTERRUPT_DEADLINE_SECONDS = 5.0


class FakeLogger:
    def log(self, level: str, message: str, **fields: object) -> None:
        pass


class SignalledServer:
    """Stands in for the HTTP server and receives SIGTERM while serving."""

    server_address = ("127.0.0.1", 0)

    def __init__(self) -> None:
        self.interrupted = False
        self.closed = False

    def __enter__(self) -> "SignalledServer":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.closed = True

    def serve_forever(self) -> None:
        deadline = time.monotonic() + INTERRUPT_DEADLINE_SECONDS
        try:
            signal.raise_signal(signal.SIGTERM)
            while time.monotonic() < deadline:
                time.sleep(0.01)
        except KeyboardInterrupt:
            self.interrupted = True
            raise
        raise AssertionError("SIGTERM did not interrupt serve_forever")


class ShutdownSignalWiringTest(unittest.TestCase):
    def test_sigterm_is_wired_to_a_handler_that_interrupts_serving(self) -> None:
        with mock.patch.object(entry.signal, "signal") as register:
            entry.install_shutdown_signals()

        handlers = {call.args[0]: call.args[1] for call in register.call_args_list}
        self.assertIn(signal.SIGTERM, handlers)
        with self.assertRaises(KeyboardInterrupt):
            handlers[signal.SIGTERM](signal.SIGTERM, None)

    def test_install_returns_previous_handlers_and_restore_puts_them_back(self) -> None:
        before = signal.getsignal(signal.SIGTERM)

        previous = entry.install_shutdown_signals()
        try:
            self.assertIs(previous[signal.SIGTERM], before)
            self.assertIsNot(signal.getsignal(signal.SIGTERM), before)
        finally:
            entry.restore_signals(previous)

        self.assertIs(signal.getsignal(signal.SIGTERM), before)


class SigtermStopsServerTest(unittest.TestCase):
    def test_sigterm_while_serving_closes_the_server_and_exits_zero(self) -> None:
        server = SignalledServer()
        config = SimpleNamespace(http=SimpleNamespace(host="127.0.0.1", port=0), roots=())
        before = signal.getsignal(signal.SIGTERM)

        with mock.patch.object(entry, "load_config", return_value=config), mock.patch.object(
            entry, "build_http_server", return_value=(server, FakeLogger())
        ):
            exit_code = entry.main([])

        self.assertEqual(exit_code, 0)
        self.assertTrue(server.interrupted)
        self.assertTrue(server.closed)
        self.assertIs(signal.getsignal(signal.SIGTERM), before)


if __name__ == "__main__":
    unittest.main()
