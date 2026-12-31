"""Graceful shutdown: SIGTERM takes the same path as Ctrl+C and the store is closed."""

from __future__ import annotations

import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from local_transport import __main__ as entry_point
from local_transport.server import TransportServer
from local_transport.store import LocalTransportStore, StorageUnavailableError
from tests.support import sample_event

JOIN_SECONDS = 10


class ShutdownTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "transport.sqlite"
        self.store = LocalTransportStore(self.db_path)
        self.server = TransportServer(("127.0.0.1", 0), self.store)
        self.addCleanup(self.server.server_close)

    def serve_in_background(self) -> tuple[threading.Thread, mock.Mock]:
        """signal.signal only works on the main thread, so the registration is recorded instead."""
        patcher = mock.patch.object(entry_point.signal, "signal")
        registration = patcher.start()
        self.addCleanup(patcher.stop)
        thread = threading.Thread(
            target=entry_point.serve_until_stopped, args=(self.server, self.store), daemon=True
        )
        thread.start()
        self.addCleanup(self.server.shutdown)
        deadline = time.monotonic() + JOIN_SECONDS
        while not registration.called and time.monotonic() < deadline:
            time.sleep(0.01)
        return thread, registration


class TestSigtermWiring(ShutdownTestCase):
    def test_a_handler_is_installed_for_sigterm(self) -> None:
        _, registration = self.serve_in_background()
        for_sigterm = [call.args for call in registration.call_args_list if call.args[0] == signal.SIGTERM]
        self.assertEqual(len(for_sigterm), 1)
        self.assertTrue(callable(for_sigterm[0][1]))

    def test_calling_the_handler_stops_the_server_and_closes_the_store(self) -> None:
        thread, registration = self.serve_in_background()
        handler = registration.call_args.args[1]
        handler(signal.SIGTERM, None)
        thread.join(JOIN_SECONDS)
        self.assertFalse(thread.is_alive(), "the serving loop did not stop")
        self.assertEqual(self.server.socket.fileno(), -1, "the listening socket stayed open")
        with self.assertRaises(StorageUnavailableError):
            self.store.publish("orders", sample_event())

    def test_the_handler_returns_at_once_instead_of_waiting_for_the_loop(self) -> None:
        """A handler runs on the serving thread, where a blocking shutdown() would deadlock."""
        handler = entry_point.install_shutdown_handlers(self.server, register=mock.Mock())
        started = time.monotonic()
        handler(signal.SIGTERM, None)  # nothing is serving: a blocking call would hang here
        self.assertLess(time.monotonic() - started, 1.0)
        self.server.serve_forever()  # the pending request ends the loop on its first turn

    def test_keyboard_interrupt_closes_the_store_too(self) -> None:
        with mock.patch.object(entry_point.signal, "signal"), \
                mock.patch.object(self.server, "serve_forever", side_effect=KeyboardInterrupt):
            entry_point.serve_until_stopped(self.server, self.store)
        self.assertEqual(self.server.socket.fileno(), -1)
        with self.assertRaises(StorageUnavailableError):
            self.store.diagnostics()


class TestSigbreakWiring(ShutdownTestCase):
    def test_sigbreak_gets_the_same_handler_as_sigterm_where_it_exists(self) -> None:
        register = mock.Mock()
        handler = entry_point.install_shutdown_handlers(self.server, register=register)
        expected = [signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):
            expected.append(signal.SIGBREAK)
        self.assertEqual([call.args[0] for call in register.call_args_list], expected)
        self.assertTrue(all(call.args[1] is handler for call in register.call_args_list))

    def test_a_platform_without_sigbreak_registers_sigterm_only(self) -> None:
        register = mock.Mock()
        with mock.patch.object(entry_point, "signal", mock.Mock(spec=["SIGTERM", "signal"], SIGTERM=15)):
            entry_point.install_shutdown_handlers(self.server, register=register)
        self.assertEqual([call.args[0] for call in register.call_args_list], [15])

    def test_the_sigbreak_handler_stops_the_server_and_closes_the_store(self) -> None:
        thread, registration = self.serve_in_background()
        handler = registration.call_args_list[0].args[1]
        handler(getattr(signal, "SIGBREAK", signal.SIGTERM), None)
        thread.join(JOIN_SECONDS)
        self.assertFalse(thread.is_alive(), "the serving loop did not stop")
        with self.assertRaises(StorageUnavailableError):
            self.store.diagnostics()


class TestStoreClose(ShutdownTestCase):
    def test_close_is_idempotent_and_keeps_what_was_stored(self) -> None:
        self.store.subscribe("orders", "billing")
        self.store.publish("orders", sample_event())
        self.store.close()
        self.store.close()
        reopened = LocalTransportStore(self.db_path)
        self.assertEqual(len(reopened.read("orders", "billing")), 1)

    def test_close_releases_a_long_poll_before_its_wait_ends(self) -> None:
        self.store.subscribe("orders", "billing")
        outcome: list[object] = []

        def long_poll() -> None:
            try:
                outcome.append(self.store.read("orders", "billing", wait_seconds=30))
            except StorageUnavailableError as exc:
                outcome.append(exc)

        reader = threading.Thread(target=long_poll, daemon=True)
        reader.start()
        time.sleep(0.2)
        self.store.close()
        reader.join(5)
        self.assertFalse(reader.is_alive(), "the long poll outlived the store")
        self.assertIsInstance(outcome[0], StorageUnavailableError)


if __name__ == "__main__":
    unittest.main()
