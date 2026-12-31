"""Held message tests: a failed message keeps its lease through the pause and is retried in place."""

from __future__ import annotations

import unittest

from ingestion.domain.errors import (
    DestinationRejectedError,
    IdempotencyRejectedError,
    IdempotencyUnavailableError,
    TransportError,
)
from ingestion.domain.resilience import WorkerPhase
from ingestion.ports.outbound import LeaseState, LeaseTicket
from tests.test_worker_resilience import (
    IDEMPOTENCY_CONFIG,
    TOPIC,
    RedeliveringTransport,
    ScriptedDestination,
    WorkerHarness,
    message,
)

MARGIN = 10.0


class ScriptedIdempotency:
    """Idempotency fake that records every operation and answers reserve from a script."""

    def __init__(self) -> None:
        self.operations: list[str] = []
        self.reserve_answers: list[LeaseTicket | Exception] = []
        self.healthy = True

    def reserve(self, key: str) -> LeaseTicket:
        self.operations.append("reserve")
        answer = self.reserve_answers.pop(0) if self.reserve_answers else LeaseTicket(LeaseState.CREATED, owner="tok")
        if isinstance(answer, Exception):
            raise answer
        return answer

    def complete(self, key: str, owner: str) -> None:
        self.operations.append("complete")

    def release(self, key: str, owner: str) -> None:
        self.operations.append("release")

    def check_health(self) -> bool:
        return self.healthy


def observe_sleeps(harness: WorkerHarness, action=None) -> list[tuple[str, str]]:
    """Records phase and destination state at every sleep; ``action`` runs with the sleep number."""
    observed: list[tuple[str, str]] = []

    def sleep(delay: float) -> None:
        harness.sleeps.append(delay)
        snapshot = harness.snapshot
        observed.append((snapshot["phase"], snapshot["dependencies"]["destination"]))
        if action:
            action(len(harness.sleeps))

    harness.worker._sleep = sleep
    return observed


class LeaseClock:
    """Time of the fakes below: it advances only when a pause, a probe or a call consumes it."""

    def __init__(self) -> None:
        self.now = 0.0

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ExpiringTransport(RedeliveringTransport):
    """Transport fake whose leases expire on the fake clock, as on the real transport."""

    def __init__(self, messages: list[dict], clock: LeaseClock, visibility: float) -> None:
        super().__init__(messages)
        self._clock = clock
        self._visibility = visibility
        self._expiry: dict[str, float] = {}

    def read(self, topic: str, max_messages: int) -> list[dict]:
        batch = super().read(topic, max_messages)
        self._expiry.update({m["receipt"]: self._clock.now + self._visibility for m in batch})
        return batch

    def extend(self, topic: str, receipts: list[str], seconds: float) -> list[str]:
        self.extensions.append((list(receipts), seconds))
        leased = [r for r in receipts if r in self.in_flight and self._expiry[r] > self._clock.now]
        self._expiry.update({r: self._clock.now + seconds for r in leased})
        return leased


class TimeConsumingDestination(ScriptedDestination):
    """Destination fake whose call and health probe consume time on the fake clock."""

    def __init__(self, clock: LeaseClock, failures: int, call_seconds: float, probe_seconds: float) -> None:
        super().__init__(failures=failures)
        self._clock = clock
        self._call_seconds = call_seconds
        self._probe_seconds = probe_seconds

    def deliver(self, event: dict) -> dict | None:
        self._clock.advance(self._call_seconds)
        return super().deliver(event)

    def check_health(self) -> bool:
        self._clock.advance(self._probe_seconds)
        return True


class TestSlowHealthProbeBeforeTheRetry(unittest.TestCase):
    """The probe answers 200 slowly: its time must not be taken from the lease of the retry."""

    def test_probe_time_plus_call_time_above_the_visibility_still_holds_the_message(self) -> None:
        clock = LeaseClock()
        harness = WorkerHarness([message("1")], TimeConsumingDestination(clock, 4, call_seconds=20, probe_seconds=11))
        harness.config["destination"]["timeout_seconds"] = 20
        harness.transport = harness.worker._transport = ExpiringTransport([message("1")], clock, visibility=30)
        harness.worker._sleep = clock.advance
        harness.poll()
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(harness.transport.reads, 1)
        self.assertEqual(harness.destination.calls, ["ord-1"] * 5)
        self.assertEqual(harness.transport.acked, ["r-1"])


class TestExtensionLength(unittest.TestCase):
    """Each failure asks for the pause plus the retry time; each retry asks for the retry time again."""

    def extensions(self, visibility: float | None = None, idempotency=None) -> list[float]:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=3), idempotency)
        if visibility is not None:
            harness.config["inputs"][0]["visibility_timeout_seconds"] = visibility
        harness.poll()
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])
        return [seconds for _, seconds in harness.transport.extensions]

    def test_visibility_longer_than_the_calls_is_the_retry_time(self) -> None:
        self.assertEqual(self.extensions(), [31.0, 30.0, 32.0, 30.0, 34.0, 30.0])

    def test_visibility_shorter_than_the_calls_gives_the_destination_timeout_plus_the_margin(self) -> None:
        retry = 5 + MARGIN
        self.assertEqual(self.extensions(visibility=6), [1 + retry, retry, 2 + retry, retry, 4 + retry, retry])

    def test_idempotency_adds_its_timeout_for_the_reservation_and_for_the_release(self) -> None:
        retry = 5 + 2 * IDEMPOTENCY_CONFIG["timeout_seconds"] + MARGIN
        extensions = self.extensions(visibility=6, idempotency=ScriptedIdempotency())
        self.assertEqual(extensions, [1 + retry, retry, 2 + retry, retry, 4 + retry, retry])


class TestSlowDestinationWithHealthyProbe(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = WorkerHarness([message("1")], ScriptedDestination(failures=3, healthy=True))
        self.observed = observe_sleeps(self.harness)
        self.harness.poll()

    def test_message_is_read_once_never_nacked_and_acked_in_the_end(self) -> None:
        transport = self.harness.transport
        self.assertEqual(transport.reads, 1)
        self.assertEqual(transport.nack_delays, [])
        self.assertEqual(transport.acked, ["r-1"])
        self.assertEqual(transport.dead, [])
        self.assertEqual(self.harness.destination.calls, ["ord-1"] * 4)
        self.assertEqual(self.harness.snapshot["counters"]["nacked"], 0)

    def test_lease_is_extended_at_each_failure_and_before_each_retry_and_delays_still_double(self) -> None:
        self.assertEqual([receipts for receipts, _ in self.harness.transport.extensions], [["r-1"]] * 6)
        self.assertEqual(self.harness.sleeps, [1.0, 2.0, 4.0])

    def test_worker_stays_paused_and_unavailable_until_the_real_call_works(self) -> None:
        self.assertEqual(self.observed, [(WorkerPhase.PAUSED.value, "unavailable")] * 3)
        snapshot = self.harness.snapshot
        self.assertEqual(snapshot["phase"], WorkerPhase.READY.value)
        self.assertEqual(snapshot["dependencies"]["destination"], "ok")
        self.assertEqual(snapshot["status"], "ok")
        self.assertEqual(self.harness.state.effective_batch_size(TOPIC, 10), 10)


class TestHeldMessageResolution(unittest.TestCase):
    def test_permanent_rejection_on_retry_goes_to_the_dlq_and_ends_the_pause(self) -> None:
        destination = ScriptedDestination(failures=1)
        harness = WorkerHarness([message("1")], destination)
        observe_sleeps(harness, lambda _: destination.raise_for.update({"ord-1": DestinationRejectedError("no")}))
        harness.poll()
        self.assertEqual(harness.transport.dead, [("r-1", "rejected by destination")])
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(harness.sleeps, [1.0])
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.READY.value)
        self.assertEqual(harness.snapshot["status"], "ok")

    def test_rest_of_the_batch_is_nacked_once_and_not_attempted_during_the_hold(self) -> None:
        harness = WorkerHarness([message("1"), message("2"), message("3")], ScriptedDestination(failures=2))
        harness.poll()
        self.assertEqual(harness.transport.nacked_receipts, [["r-2", "r-3"]])
        self.assertEqual(harness.transport.nack_delays, [1.0])
        self.assertEqual(harness.destination.calls, ["ord-1"] * 3)
        self.assertEqual(harness.transport.acked, ["r-1"])
        harness.poll()
        self.assertEqual(harness.transport.acked, ["r-1", "r-2", "r-3"])

    def test_stop_while_holding_returns_the_message_without_delay(self) -> None:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=5))
        observe_sleeps(harness, lambda _: harness.worker.stop())
        harness.poll()
        self.assertEqual(harness.transport.nack_delays, [0.0])
        self.assertEqual(harness.transport.nacked_receipts, [["r-1"]])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual([m["receipt"] for m in harness.transport.queue], ["r-1"])

    def test_stop_while_the_health_probe_fails_returns_the_message_without_delay(self) -> None:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=5, healthy=False))
        observe_sleeps(harness, lambda number: harness.worker.stop() if number == 2 else None)
        harness.poll()
        self.assertEqual(harness.transport.nack_delays, [0.0])
        self.assertEqual(harness.destination.calls, ["ord-1"])


def expire_on_refusal(harness: WorkerHarness) -> None:
    """A refused extension means the lease expired: the transport itself returns the message, without a nack."""
    transport = harness.transport
    scripted = transport.extend

    def extend(topic: str, receipts: list[str], seconds: float) -> list[str]:
        extended = scripted(topic, receipts, seconds)
        expired = [transport.in_flight.pop(r) for r in receipts if r not in extended and r in transport.in_flight]
        transport.queue = expired + transport.queue
        return extended

    transport.extend = extend


class TestExpiredReceiptIsNotNacked(unittest.TestCase):
    """An expired receipt comes back by lease expiry: a nack would return nothing and must not be counted."""

    def expired(self, messages: list[dict], failures: int, answers: list[list[str]]) -> WorkerHarness:
        harness = WorkerHarness(messages, ScriptedDestination(failures=failures))
        harness.transport.extension_answers = answers
        expire_on_refusal(harness)
        harness.poll()
        return harness

    def assert_pause_ended_and_message_is_acked_later(self, harness: WorkerHarness, receipts: list[str]) -> None:
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.RECOVERING_SINGLE.value)
        self.assertEqual(harness.snapshot["dependencies"]["destination"], "ok")
        harness.poll(len(receipts))
        self.assertEqual(sorted(harness.transport.acked), receipts)

    def test_at_the_first_hold_only_the_rest_of_the_batch_is_nacked_and_counted(self) -> None:
        harness = self.expired([message("1"), message("2")], 1, [[]])
        self.assertEqual(harness.transport.nacked_receipts, [["r-2"]])
        self.assertEqual(harness.transport.nack_delays, [1.0])
        self.assertEqual(harness.snapshot["counters"]["nacked"], 1)
        self.assertEqual(harness.sleeps, [1.0])
        self.assert_pause_ended_and_message_is_acked_later(harness, ["r-1", "r-2"])

    def test_at_the_first_hold_of_a_single_message_nothing_is_nacked(self) -> None:
        harness = self.expired([message("1")], 1, [[]])
        self.assertEqual(harness.transport.nacked_receipts, [])
        self.assertEqual(harness.snapshot["counters"]["nacked"], 0)
        self.assertEqual(harness.sleeps, [1.0])
        self.assert_pause_ended_and_message_is_acked_later(harness, ["r-1"])

    def test_before_the_retry_nothing_is_nacked_and_the_destination_is_not_called(self) -> None:
        harness = self.expired([message("1")], 1, [["r-1"], []])
        self.assertEqual(harness.transport.nacked_receipts, [])
        self.assertEqual(harness.snapshot["counters"]["nacked"], 0)
        self.assertEqual(harness.sleeps, [1.0])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assert_pause_ended_and_message_is_acked_later(harness, ["r-1"])

    def test_on_a_later_attempt_nothing_is_nacked_and_the_pause_keeps_the_new_delay(self) -> None:
        harness = self.expired([message("1")], 2, [["r-1"], ["r-1"], []])
        self.assertEqual(harness.transport.nacked_receipts, [])
        self.assertEqual(harness.snapshot["counters"]["nacked"], 0)
        self.assertEqual(harness.sleeps, [1.0, 2.0])
        self.assertEqual(harness.destination.calls, ["ord-1", "ord-1"])
        harness.poll()
        self.assertEqual(harness.transport.acked, ["r-1"])

    def test_transport_error_still_nacks_the_held_receipt_and_counts_it(self) -> None:
        for answers, nacked in (([TransportError("down")], [["r-1", "r-2"]]), ([["r-1"], ValueError("x")], [["r-2"], ["r-1"]])):
            with self.subTest(answers=answers):
                harness = self.expired([message("1"), message("2")], 1, answers)
                self.assertEqual(harness.transport.nacked_receipts, nacked)
                self.assertEqual(harness.snapshot["counters"]["nacked"], 2)


class TestFallbackToNack(unittest.TestCase):
    def fallen_back(self, answer: list[str] | Exception) -> WorkerHarness:
        harness = WorkerHarness([message("1"), message("2")], ScriptedDestination(failures=1))
        harness.transport.extension_answers = [answer]
        harness.poll()
        return harness

    def assert_nacked_with_delay(self, harness: WorkerHarness) -> None:
        self.assertEqual(harness.transport.nacked_receipts, [["r-1", "r-2"]])
        self.assertEqual(harness.transport.nack_delays, [1.0])
        self.assertEqual(harness.sleeps, [1.0])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.RECOVERING_SINGLE.value)
        self.assertEqual(harness.snapshot["dependencies"]["destination"], "ok")
        harness.poll(2)
        self.assertEqual(harness.transport.acked, ["r-1", "r-2"])

    def test_transport_error_on_extension_falls_back(self) -> None:
        self.assert_nacked_with_delay(self.fallen_back(TransportError("extension refused")))

    def lost_before_the_retry(self, answer: list[str] | Exception) -> WorkerHarness:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=1))
        harness.transport.extension_answers = [["r-1"], answer]
        harness.poll()
        return harness

    def assert_returned_without_delay_and_without_a_call(self, harness: WorkerHarness) -> None:
        self.assertEqual(harness.transport.nacked_receipts, [["r-1"]])
        self.assertEqual(harness.transport.nack_delays, [0.0])
        self.assertEqual(harness.sleeps, [1.0])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.RECOVERING_SINGLE.value)
        self.assertEqual(harness.snapshot["dependencies"]["destination"], "ok")
        harness.poll()
        self.assertEqual(harness.transport.acked, ["r-1"])

    def test_transport_error_before_the_retry_returns_the_message_without_calling(self) -> None:
        self.assert_returned_without_delay_and_without_a_call(self.lost_before_the_retry(TransportError("down")))

    def test_unexpected_error_of_the_extension_falls_back_and_returns_the_whole_batch(self) -> None:
        self.assert_nacked_with_delay(self.fallen_back(ValueError("unmapped")))

    def test_extension_lost_on_a_later_attempt_returns_the_message_with_the_new_delay(self) -> None:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=2))
        harness.transport.extension_answers = [["r-1"], ["r-1"], TransportError("down")]
        harness.poll()
        self.assertEqual(harness.transport.nacked_receipts, [["r-1"]])
        self.assertEqual(harness.transport.nack_delays, [2.0])
        self.assertEqual(harness.sleeps, [1.0, 2.0])
        self.assertEqual(harness.destination.calls, ["ord-1", "ord-1"])
        harness.poll()
        self.assertEqual(harness.transport.acked, ["r-1"])

    def test_extension_lost_while_the_health_probe_fails_returns_the_message(self) -> None:
        destination = ScriptedDestination(failures=1, healthy=False)
        harness = WorkerHarness([message("1")], destination)
        harness.transport.extension_answers = [["r-1"], TransportError("down")]
        observe_sleeps(harness, lambda number: setattr(destination, "healthy", number >= 2))
        harness.poll()
        self.assertEqual(harness.transport.nack_delays, [2.0])
        self.assertEqual(harness.sleeps, [1.0, 2.0])
        self.assertEqual(destination.calls, ["ord-1"])

    def test_output_publish_failure_on_the_retry_returns_the_message_as_before(self) -> None:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=1))
        harness.transport.publish_failures = 1
        harness.poll()
        self.assertEqual(len(harness.transport.extensions), 2)
        self.assertEqual(harness.transport.nack_delays, [2.0])
        self.assertEqual(harness.sleeps, [1.0, 2.0])
        self.assertEqual(harness.snapshot["dependencies"], {"transport": "unavailable", "destination": "ok"})


class TestHeldMessageWithIdempotency(unittest.TestCase):
    def test_key_is_released_on_each_failed_attempt_and_reserved_again_on_the_retry(self) -> None:
        idempotency = ScriptedIdempotency()
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=2), idempotency)
        harness.poll()
        self.assertEqual(
            idempotency.operations, ["reserve", "release", "reserve", "release", "reserve", "complete"]
        )
        self.assertEqual(harness.transport.acked, ["r-1"])
        self.assertEqual(harness.transport.nack_delays, [])

    def test_fail_closed_holds_the_message_until_the_reservation_works(self) -> None:
        idempotency = ScriptedIdempotency()
        idempotency.reserve_answers = [IdempotencyUnavailableError("down"), IdempotencyUnavailableError("down")]
        harness = WorkerHarness([message("1")], ScriptedDestination(), idempotency)
        states: list[str] = []
        harness.worker._sleep = lambda delay: states.append(harness.snapshot["dependencies"]["idempotency"])
        harness.poll()
        self.assertEqual(states, ["unavailable", "unavailable"])
        self.assertEqual(idempotency.operations, ["reserve", "reserve", "reserve", "complete"])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual(len(harness.transport.extensions), 4)
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(harness.transport.acked, ["r-1"])
        self.assertEqual(harness.snapshot["dependencies"]["idempotency"], "ok")

    def test_destination_stays_unavailable_when_the_retry_fails_on_idempotency_before_calling_it(self) -> None:
        idempotency = ScriptedIdempotency()
        created = LeaseTicket(LeaseState.CREATED, owner="tok")
        idempotency.reserve_answers = [created, IdempotencyUnavailableError("down")]
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=1), idempotency)
        observed: list[tuple[str, dict]] = []
        harness.worker._sleep = lambda delay: observed.append(
            (harness.snapshot["status"], dict(harness.snapshot["dependencies"]))
        )
        harness.poll()
        down = {"transport": "ok", "destination": "unavailable", "idempotency": "unavailable"}
        self.assertEqual(observed[1], ("unavailable", down))
        self.assertEqual(harness.destination.calls, ["ord-1", "ord-1"])
        self.assertEqual(harness.transport.acked, ["r-1"])
        self.assertEqual(harness.snapshot["status"], "ok")

    def test_key_rejected_on_the_retry_ends_the_hold_and_returns_the_message(self) -> None:
        idempotency = ScriptedIdempotency()
        created = LeaseTicket(LeaseState.CREATED, owner="tok")
        idempotency.reserve_answers = [created, IdempotencyRejectedError("bad key")]
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=1), idempotency)
        harness.poll()
        self.assertEqual(harness.transport.nack_delays, [2.0])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual(harness.snapshot["phase"], WorkerPhase.RECOVERING_SINGLE.value)
        self.assertEqual(harness.snapshot["dependencies"]["destination"], "ok")

    def test_fail_closed_waits_for_the_idempotency_health_probe(self) -> None:
        idempotency = ScriptedIdempotency()
        idempotency.reserve_answers = [IdempotencyUnavailableError("down")]
        idempotency.healthy = False
        harness = WorkerHarness([message("1")], ScriptedDestination(), idempotency)
        observe_sleeps(harness, lambda number: setattr(idempotency, "healthy", number >= 3))
        harness.poll()
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])
        self.assertEqual(idempotency.operations, ["reserve", "reserve", "complete"])

    def test_key_in_progress_on_the_retry_returns_the_message_for_the_lease_time(self) -> None:
        idempotency = ScriptedIdempotency()
        idempotency.reserve_answers = [
            LeaseTicket(LeaseState.CREATED, owner="tok"),
            LeaseTicket(LeaseState.IN_PROGRESS, retry_after_seconds=7),
        ]
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=1), idempotency)
        harness.poll()
        self.assertEqual(idempotency.operations, ["reserve", "release", "reserve"])
        self.assertEqual(harness.transport.nack_delays, [7.0])
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual(harness.transport.acked, [])
        self.assertEqual(harness.sleeps, [1.0])
        self.assertNotEqual(harness.snapshot["phase"], WorkerPhase.PAUSED.value)

    def test_completed_key_on_the_retry_acks_without_calling_the_destination_again(self) -> None:
        idempotency = ScriptedIdempotency()
        idempotency.reserve_answers = [LeaseTicket(LeaseState.CREATED, owner="tok"), LeaseTicket(LeaseState.COMPLETED)]
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=1), idempotency)
        harness.poll()
        self.assertEqual(harness.destination.calls, ["ord-1"])
        self.assertEqual(harness.transport.acked, ["r-1"])
        self.assertEqual(harness.snapshot["counters"]["duplicates"], 1)


if __name__ == "__main__":
    unittest.main()
