"""Edge cases of the failure handling ported from the v1 distributor suite."""

from __future__ import annotations

import unittest

from distributor.domain.errors import PermanentTransportError, TransportError
from distributor.domain.projection import MAX_EVENT_BYTES

from tests.test_worker_resilience import ScriptedTransport, build, config, message

SOURCE = "analyses.decided"


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def log(self, level: str, text: str, event=None, **fields) -> None:
        self.records.append((level, text))

    def count(self, text: str) -> int:
        return sum(1 for _, logged in self.records if logged == text)


class ExpiringTransport(ScriptedTransport):
    """Receipts are already expired when the worker answers the broker."""

    def ack(self, topic: str, receipt: str) -> bool:
        return False

    def nack(self, topic, receipts, reason, delay_seconds=0.0, permanent=False) -> int:
        return 0


class FlakyAckTransport(ScriptedTransport):
    """The first acknowledgements fail; the broker redelivers what was returned with a delay."""

    def __init__(self, queues: dict[str, list[dict]], ack_failures: int) -> None:
        super().__init__(queues)
        self.ack_failures = ack_failures

    def ack(self, topic: str, receipt: str) -> bool:
        if self.ack_failures > 0:
            self.ack_failures -= 1
            raise TransportError("ack failed")
        return super().ack(topic, receipt)

    def nack(self, topic, receipts, reason, delay_seconds=0.0, permanent=False) -> int:
        if not permanent:
            self.queues[topic].extend(message(receipt) for receipt in receipts)
        return super().nack(topic, receipts, reason, delay_seconds, permanent)


def poison(receipt: str) -> dict:
    return message(receipt, note="x" * MAX_EVENT_BYTES)


def with_logger(worker, logger: RecordingLogger):
    worker._logger = logger
    return worker


class TestPoisonInBatch(unittest.TestCase):
    def test_five_interleaved_poison_messages_do_not_take_the_good_ones(self) -> None:
        batch = [item for n in range(5) for item in (poison(f"bad{n}"), message(f"good{n}"))]
        transport = ScriptedTransport({SOURCE: batch})
        worker, state, clock = build(config([SOURCE]), transport)

        worker.poll_once()

        self.assertEqual(transport.rejected, [f"bad{n}" for n in range(5)])
        self.assertEqual(transport.acked, [f"good{n}" for n in range(5)])
        counters = state.snapshot()["counters"]
        self.assertEqual((counters["dead_lettered"], counters["acked"], counters["published"]), (5, 5, 10))
        self.assertEqual((clock.sleeps, transport.delayed), ([], []))

    def test_recovery_after_an_outage_starts_one_by_one_and_spares_the_good_messages(self) -> None:
        transport = ScriptedTransport({SOURCE: [poison("bad0"), message("good0"), poison("bad1"), message("good1")]})
        transport.read_failures[SOURCE] = 1
        worker, _, clock = build(config([SOURCE]), transport)

        for _ in range(6):
            worker.poll_once()
            clock.now += 120

        self.assertEqual(transport.reads[1], (SOURCE, 1))
        self.assertEqual(transport.rejected, ["bad0", "bad1"])
        self.assertEqual(transport.acked, ["good0", "good1"])


class TestExpiredReceipt(unittest.TestCase):
    def test_expired_receipt_on_ack_is_a_warning_and_not_a_failure(self) -> None:
        transport = ExpiringTransport({SOURCE: [message("r1")]})
        worker, state, clock = build(config([SOURCE]), transport)
        logger = RecordingLogger()

        with_logger(worker, logger).poll_once()

        snapshot = state.snapshot()
        self.assertEqual((snapshot["counters"]["acked"], snapshot["counters"]["published"]), (0, 2))
        self.assertEqual((snapshot["status"], clock.sleeps), ("ok", []))
        self.assertEqual(logger.count("expired receipt on ack"), 1)

    def test_expired_receipt_on_permanent_rejection_is_only_a_warning(self) -> None:
        transport = ExpiringTransport({SOURCE: [poison("r1")]})
        worker, state, clock = build(config([SOURCE]), transport)
        logger = RecordingLogger()

        with_logger(worker, logger).poll_once()

        snapshot = state.snapshot()
        self.assertEqual(snapshot["counters"]["dead_lettered"], 0)
        self.assertEqual((snapshot["status"], clock.sleeps), ("ok", []))
        self.assertEqual(logger.count("permanent rejection"), 1)
        self.assertEqual(logger.count("expired receipt on permanent rejection"), 1)
        self.assertIn(("warn", "expired receipt on permanent rejection"), logger.records)


class TestAckFailure(unittest.TestCase):
    def test_failed_ack_repeats_the_publication_with_the_same_ids(self) -> None:
        transport = FlakyAckTransport({SOURCE: [message("r1")]}, ack_failures=1)
        worker, state, clock = build(config([SOURCE]), transport)

        worker.poll_once()
        self.assertEqual(state.snapshot()["counters"]["acked"], 0)
        self.assertEqual(state.snapshot()["status"], "unavailable")
        clock.now += 120
        worker.poll_once()

        self.assertEqual(transport.acked, ["r1"])
        self.assertEqual(state.snapshot()["status"], "ok")
        for topic in ("accounting.entries", "analytics.events"):
            ids = [event["id"] for published_topic, event in transport.published if published_topic == topic]
            self.assertEqual(len(ids), 2)
            self.assertEqual(len(set(ids)), 1)


class TestMultibyteSize(unittest.TestCase):
    def test_accented_text_close_to_the_limit_is_published_unchanged(self) -> None:
        text = "\u00e9" * 125_000
        transport = ScriptedTransport({SOURCE: [message("r1", note=text)]})
        worker, _, _ = build(config([SOURCE]), transport)

        worker.poll_once()

        self.assertEqual((transport.rejected, transport.acked), ([], ["r1"]))
        notes = [event["data"]["note"] for topic, event in transport.published if topic == "analytics.events"]
        self.assertEqual(notes, [text])


if __name__ == "__main__":
    unittest.main()


class TestPartialFanOut(unittest.TestCase):
    """A permanent broker rejection on a later target: delivery is at-least-once per target, never atomic."""

    def test_permanent_rejection_on_a_later_target_keeps_the_earlier_publication(self) -> None:
        transport = ScriptedTransport({SOURCE: [message("r1")]})
        transport.publish_errors["analytics.events"] = PermanentTransportError("content rejected")
        worker, state, _ = build(config([SOURCE]), transport)

        worker.poll_once()

        self.assertEqual([topic for topic, _ in transport.published], ["accounting.entries"])
        self.assertEqual(transport.rejected, ["r1"])
        self.assertEqual(transport.acked, [])
        self.assertEqual(transport.delayed, [])
        counters = state.snapshot()["counters"]
        self.assertEqual(counters["dead_lettered"], 1)
        self.assertEqual(counters["published"], 1)
        self.assertEqual(counters["acked"], 0)

    def test_redrive_after_a_partial_fan_out_repeats_the_same_event_ids(self) -> None:
        transport = ScriptedTransport({SOURCE: [message("r1")]})
        transport.publish_errors["analytics.events"] = PermanentTransportError("content rejected")
        worker, state, _ = build(config([SOURCE]), transport)
        worker.poll_once()

        del transport.publish_errors["analytics.events"]
        transport.queues[SOURCE].append(message("r1"))
        worker.poll_once()

        first = [event["id"] for topic, event in transport.published if topic == "accounting.entries"]
        second = [event["id"] for topic, event in transport.published if topic == "analytics.events"]
        self.assertEqual(len(first), 2)
        self.assertEqual(len(set(first)), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(transport.rejected, ["r1"])
        self.assertEqual(transport.acked, ["r1"])
        self.assertEqual(state.snapshot()["counters"]["dead_lettered"], 1)
