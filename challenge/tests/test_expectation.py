"""Unit tests for the expected results the acceptance harness derives from RULES.md."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

CHALLENGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHALLENGE_ROOT / "acceptance"))

import expectation  # noqa: E402

SAMPLES = CHALLENGE_ROOT / "samples"


def _observed_from(expected: expectation.Expectation) -> expectation.Observed:
    return expectation.Observed(
        analytics=list(expected.analytics),
        accounting=list(expected.accounting),
        dispatches=list(expected.dispatches),
        dead_letters={topic: list(ids) for topic, ids in expected.dead_letters.items()},
    )


class TestRulesTable(unittest.TestCase):
    def test_every_boundary_of_the_rules_document(self) -> None:
        cases = {
            (0, "channel-a"): ("rejected", "zero amount"),
            (0, "channel-c"): ("rejected", "zero amount"),
            (1, "channel-a"): ("approved", "within limit"),
            (100_000, "channel-b"): ("approved", "within limit"),
            (100_001, "channel-b"): ("rejected", "amount above limit"),
            (100_001, "channel-c"): ("rejected", "amount above limit"),
            (50_000, "channel-c"): ("approved", "within limit"),
            (50_001, "channel-c"): ("rejected", "amount above channel limit"),
            (50_001, "channel-a"): ("approved", "within limit"),
        }
        for (amount, channel), outcome in cases.items():
            with self.subTest(amount=amount, channel=channel):
                self.assertEqual(expectation.expected_outcome(amount, channel), outcome)


class TestBoundaryOrders(unittest.TestCase):
    def setUp(self) -> None:
        self.samples = expectation.load_samples(SAMPLES)
        self.boundary = expectation.boundary_events()

    def test_boundary_amounts_per_channel(self) -> None:
        amounts = {
            topic: sorted(expectation.read_order(topic, event).amount_cents for event in events)
            for topic, events in self.boundary.items()
        }
        self.assertEqual(
            amounts,
            {
                "orders.channel-a": [0, 1, 100_000, 100_001],
                "orders.channel-b": [0, 1, 100_000, 100_001],
                "orders.channel-c": [0, 1, 50_000, 50_001],
            },
        )

    def test_boundary_orders_are_not_in_the_published_samples(self) -> None:
        sample_text = "".join(path.read_text(encoding="utf-8") for path in SAMPLES.glob("*.json"))
        for topic, events in self.boundary.items():
            for event in events:
                self.assertNotIn(event["id"], sample_text)
                self.assertNotIn(expectation.read_order(topic, event).order_id, sample_text)


class TestFarOrders(unittest.TestCase):
    """Amounts far from every limit, so a rule that is right only near the boundaries is caught."""

    def test_far_amounts_per_channel(self) -> None:
        self.assertEqual(
            expectation.FAR_AMOUNTS,
            {
                "channel-a": (75_000, 200_000, 1_000_000),
                "channel-b": (75_000, 200_000, 1_000_000),
                "channel-c": (25_000, 75_000, 100_000, 500_000),
            },
        )

    def test_far_amounts_reach_every_rule_away_from_its_limit(self) -> None:
        reasons = {
            channel: [expectation.expected_outcome(amount, channel)[1] for amount in amounts]
            for channel, amounts in expectation.FAR_AMOUNTS.items()
        }
        self.assertEqual(reasons["channel-a"], ["within limit", "amount above limit", "amount above limit"])
        self.assertEqual(
            reasons["channel-c"],
            ["within limit", "amount above channel limit", "amount above channel limit", "amount above limit"],
        )

    def test_hidden_events_are_the_boundary_and_the_far_orders(self) -> None:
        hidden = expectation.hidden_events()
        boundary = expectation.boundary_events()
        for channel, amounts in expectation.FAR_AMOUNTS.items():
            topic = f"orders.{channel}"
            got = [expectation.read_order(topic, event).amount_cents for event in hidden[topic]]
            self.assertEqual(got[: len(boundary[topic])], list(expectation.BOUNDARY_AMOUNTS[channel]))
            self.assertEqual(got[len(boundary[topic]) :], list(amounts))

    def test_far_orders_are_not_in_the_published_samples(self) -> None:
        sample_text = "".join(path.read_text(encoding="utf-8") for path in SAMPLES.glob("*.json"))
        for events in expectation.hidden_events().values():
            for event in events:
                self.assertNotIn(event["id"], sample_text)


class TestDrawnAmounts(unittest.TestCase):
    def test_same_seed_gives_the_same_amounts(self) -> None:
        self.assertEqual(expectation.drawn_amounts(7), expectation.drawn_amounts(7))

    def test_different_seeds_give_different_amounts(self) -> None:
        draws = {tuple(sorted(expectation.drawn_amounts(seed).items())) for seed in range(20)}
        self.assertEqual(len(draws), 20)

    def test_every_channel_gets_one_amount_inside_each_band_of_the_rules(self) -> None:
        for seed in range(50):
            for channel, amounts in expectation.drawn_amounts(seed).items():
                with self.subTest(seed=seed, channel=channel):
                    low, middle, high = amounts
                    self.assertTrue(1 < low < expectation.CHANNEL_C_LIMIT_CENTS)
                    self.assertTrue(expectation.CHANNEL_C_LIMIT_CENTS + 1 < middle < expectation.GENERAL_LIMIT_CENTS)
                    self.assertTrue(expectation.GENERAL_LIMIT_CENTS + 1 < high)

    def test_probe_amounts_join_boundary_far_and_drawn(self) -> None:
        probe = expectation.probe_amounts(11)
        self.assertEqual(set(probe), set(expectation.BOUNDARY_AMOUNTS))
        for channel, amounts in probe.items():
            self.assertEqual(
                amounts,
                expectation.BOUNDARY_AMOUNTS[channel]
                + expectation.FAR_AMOUNTS[channel]
                + expectation.drawn_amounts(11)[channel],
            )


class TestExpectation(unittest.TestCase):
    def setUp(self) -> None:
        self.expected = expectation.build_expectation(expectation.load_samples(SAMPLES))

    def test_sample_totals_are_computed_from_the_sample_files(self) -> None:
        self.assertEqual(self.expected.received, 17)
        self.assertEqual(len(self.expected.analytics), 15)
        self.assertEqual(len(self.expected.accounting), 7)
        self.assertEqual(len(self.expected.dispatches), 21)
        self.assertEqual(self.expected.dead_letters, {"orders.channel-b": ("b-0006",)})

    def test_expected_content_is_exact(self) -> None:
        self.assertIn(("order-c-002", "rejected", "amount above channel limit"), self.expected.analytics)
        self.assertIn(("order-a-001", 12500), self.expected.accounting)
        self.assertIn(("order-a-003", "sms", "analysis-rejected"), self.expected.dispatches)
        self.assertNotIn(("order-a-003", "email", "analysis-rejected"), self.expected.dispatches)
        self.assertIn(("order-a-001", "whatsapp", "analysis-approved"), self.expected.dispatches)

    def test_identical_results_have_no_differences(self) -> None:
        self.assertEqual(expectation.differences(self.expected, _observed_from(self.expected)), [])

    def test_inverted_decision_is_reported(self) -> None:
        observed = _observed_from(self.expected)
        observed.analytics = [
            (order_id, "approved" if decision == "rejected" else "rejected", reason)
            for order_id, decision, reason in observed.analytics
        ]
        problems = expectation.differences(self.expected, observed)
        self.assertTrue(any("analytics" in line and "order-a-001" in line for line in problems), problems)

    def test_wrong_reason_is_reported(self) -> None:
        observed = _observed_from(self.expected)
        observed.analytics[0] = (*observed.analytics[0][:2], "some other reason")
        self.assertEqual(len(expectation.differences(self.expected, observed)), 2)

    def test_duplicate_missing_and_wrong_dead_letter_are_reported(self) -> None:
        observed = _observed_from(self.expected)
        observed.accounting.append(observed.accounting[0])
        observed.dispatches.pop()
        observed.dead_letters = {"orders.channel-b": ["b-0001"]}
        problems = "\n".join(expectation.differences(self.expected, observed))
        self.assertIn("unexpected accounting", problems)
        self.assertIn("missing dispatch", problems)
        self.assertIn("b-0006", problems)
        self.assertIn("b-0001", problems)


if __name__ == "__main__":
    unittest.main()
