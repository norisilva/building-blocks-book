"""Regression tests: envelope without object data, on_no_subscriber policy and stop signals."""

from __future__ import annotations

import signal
import unittest
from unittest import mock

from communication import __main__ as entry_point
from tests.test_worker_resilience import WorkerHarness, decided_event, message


def with_data(event_id: str, data: object) -> dict:
    event = decided_event(event_id)
    event["data"] = data
    return {"receipt": f"r-{event_id}", "event": event}


def without_data(event_id: str) -> dict:
    event = decided_event(event_id)
    del event["data"]
    return {"receipt": f"r-{event_id}", "event": event}


class TestEventWithoutObjectData(unittest.TestCase):
    def test_data_that_is_not_an_object_goes_to_the_dead_letter_queue_alone(self) -> None:
        bad = (with_data("str", "{not json"), with_data("num", 42), with_data("list", [1]), with_data("null", None))
        for poison in (*bad, without_data("absent")):
            with self.subTest(poison["receipt"]):
                harness = WorkerHarness([[message("a"), poison, message("c")]])
                harness.worker.poll_once()
                self.assertEqual(harness.transport.acked, ["r-a", "r-c"])
                self.assertEqual(harness.transport.rejected, [poison["receipt"]])
                self.assertEqual(harness.transport.reasons, ["event missing object data"])
                self.assertEqual(harness.transport.delayed, [])
                self.assertEqual(harness.counters()["dead_lettered"], 1)
                self.assertEqual(harness.counters()["no_rule"], 0)
                self.assertIn(("error", "permanent content rejection"), harness.logger.records)


class NoSubscriberHarness(WorkerHarness):
    def __init__(self, policy: str) -> None:
        super().__init__([[message("a"), message("b")]])
        self.config["output"]["on_no_subscriber"] = policy
        self.transport.publish = self._publish_to_nobody  # type: ignore[method-assign]
        self.attempts = 0

    def _publish_to_nobody(self, topic: str, event: dict) -> int:
        self.attempts += 1
        return 0


class TestOnNoSubscriber(unittest.TestCase):
    def test_reject_stops_the_batch_and_returns_every_message_with_a_delay(self) -> None:
        harness = NoSubscriberHarness("reject")
        harness.worker.poll_once()
        self.assertEqual(harness.attempts, 1)
        self.assertEqual(harness.transport.acked, [])
        self.assertEqual(harness.transport.rejected, [])
        self.assertEqual([receipts for receipts, _ in harness.transport.delayed], [["r-a", "r-b"]])
        self.assertEqual(len(harness.sleeps), 1)
        counters = harness.counters()
        self.assertEqual((counters["no_subscriber"], counters["published"], counters["nacked"]), (1, 0, 2))

    def test_continue_acknowledges_the_messages_and_counts_the_publishes(self) -> None:
        harness = NoSubscriberHarness("continue")
        harness.worker.poll_once()
        self.assertEqual(harness.transport.acked, ["r-a", "r-b"])
        self.assertEqual(harness.transport.rejected, [])
        self.assertEqual(harness.transport.delayed, [])
        self.assertEqual(harness.sleeps, [])
        counters = harness.counters()
        self.assertEqual(counters["no_subscriber"], harness.attempts)
        self.assertEqual(counters["published"], harness.attempts)
        self.assertEqual(counters["acked"], 2)
        self.assertGreaterEqual(harness.attempts, 2)


class TestStopSignals(unittest.TestCase):
    def test_every_stop_signal_of_the_platform_interrupts_the_server(self) -> None:
        with mock.patch.object(signal, "signal") as register:
            entry_point.install_stop_signals()
        registered = {call.args[0]: call.args[1] for call in register.call_args_list}
        expected = {getattr(signal, name) for name in ("SIGTERM", "SIGBREAK") if hasattr(signal, name)}
        self.assertEqual(set(registered), expected)
        for handler in registered.values():
            with self.assertRaises(KeyboardInterrupt):
                handler(0, None)

    def test_console_break_is_registered_where_the_platform_has_it(self) -> None:
        with mock.patch.object(signal, "SIGBREAK", 21, create=True), mock.patch.object(signal, "signal") as register:
            entry_point.install_stop_signals()
        self.assertIn(21, [call.args[0] for call in register.call_args_list])

    def test_main_installs_the_stop_signals_before_serving(self) -> None:
        calls: list[str] = []
        built = (mock.Mock(), mock.Mock(), mock.Mock())
        with (
            mock.patch.object(entry_point, "load_config_and_templates", return_value=({}, {})),
            mock.patch.object(entry_point, "build_app", return_value=built),
            mock.patch.object(entry_point, "install_stop_signals", side_effect=lambda: calls.append("signals")),
            mock.patch.object(entry_point, "serve_until_stopped", side_effect=lambda *a: calls.append("serve") or 0),
        ):
            self.assertEqual(entry_point.main(["--config", "x.json"]), 0)
        self.assertEqual(calls, ["signals", "serve"])


if __name__ == "__main__":
    unittest.main()
