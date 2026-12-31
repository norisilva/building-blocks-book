"""Regression tests for the second hostile audit: surviving mutants and the slow destination."""

from __future__ import annotations

import unittest

from ingestion.domain.cloudevents import _subject_from_path
from ingestion.domain.errors import MappingError
from ingestion.domain.specification import json_equals, matches_specification
from tests.test_worker_resilience import ScriptedDestination, WorkerHarness, message


class TestSubjectAcceptsOnlyTextOrNumber(unittest.TestCase):
    def test_number_becomes_text(self) -> None:
        self.assertEqual(_subject_from_path("$.n", {}, {}, {"data": {"n": 7}}), "7")

    def test_boolean_list_and_object_are_not_a_subject(self) -> None:
        for value in (True, False, ["a"], {"a": 1}, None):
            with self.subTest(value=value):
                with self.assertRaises(MappingError):
                    _subject_from_path("$.n", {}, {}, {"data": {"n": value}})


class TestJsonEqualsAcrossTypes(unittest.TestCase):
    def test_object_against_a_scalar_is_different_and_does_not_fail(self) -> None:
        self.assertFalse(json_equals({"a": 1}, "a"))
        self.assertFalse(json_equals(1, {"a": 1}))
        self.assertFalse(matches_specification({"path": "$.v", "eq": {"a": 1}}, {"data": {"v": "a"}}))
        self.assertTrue(json_equals({"a": [1, {"b": None}]}, {"a": [1, {"b": None}]}))


class TestSlowDestinationHoldsTheMessage(unittest.TestCase):
    """The health probe answers while the call fails: the message is held and retried, not delivered again."""

    def test_each_failed_attempt_retries_the_held_message_without_reading_it_again(self) -> None:
        harness = WorkerHarness([message("1")], ScriptedDestination(failures=2, healthy=True))
        harness.poll(3)
        self.assertEqual(harness.transport.reads, 3)
        self.assertEqual(harness.destination.calls, ["ord-1", "ord-1", "ord-1"])
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(len(harness.transport.extensions), 4)
        self.assertEqual(harness.transport.acked, ["r-1"])
        self.assertEqual(harness.transport.dead, [])

    def test_pause_does_not_end_while_the_health_probe_fails(self) -> None:
        destination = ScriptedDestination(failures=1, healthy=False)
        harness = WorkerHarness([message("1")], destination)

        def recover_on_third_probe(delay: float) -> None:
            harness.sleeps.append(delay)
            destination.healthy = len(harness.sleeps) >= 3

        harness.worker._sleep = recover_on_third_probe
        harness.poll(1)
        self.assertEqual(harness.sleeps, [1.0, 2.0, 4.0])
        self.assertEqual(destination.calls, ["ord-1", "ord-1"])
        self.assertEqual(len(harness.transport.extensions), 4)
        self.assertEqual(harness.transport.nack_delays, [])
        self.assertEqual(harness.transport.acked, ["r-1"])


if __name__ == "__main__":
    unittest.main()
