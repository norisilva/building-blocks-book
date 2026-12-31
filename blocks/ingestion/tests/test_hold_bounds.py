"""Loader bounds that keep the hold of a slow destination from falling back to a nack."""

from __future__ import annotations

import unittest
from typing import Any

from ingestion.application import worker
from ingestion.config import loader
from ingestion.config.loader import ConfigurationError, validate_config


def config(
    timeout: float,
    visibility: float,
    per_input: bool = False,
    idempotency_timeout: float | None = None,
    max_pause: float = 60,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "topic": "orders.channel-a",
        "event_type": "example.analysis.requested.v1",
        "mapping": {"order_id": "$.order.id"},
    }
    transport: dict[str, Any] = {"url": "http://127.0.0.1:8090"}
    if per_input:
        transport["visibility_timeout_seconds"] = 3600
        entry["visibility_timeout_seconds"] = visibility
    else:
        transport["visibility_timeout_seconds"] = visibility
    raw: dict[str, Any] = {
        "subscription": "product-example",
        "transport": transport,
        "resilience": {"initial_pause_seconds": 0.01, "max_pause_seconds": max_pause},
        "inputs": [entry],
        "destination": {"url": "http://127.0.0.1:8200/v1/events", "timeout_seconds": timeout},
        "output": {"topic": "analyses.decided", "event_type": "example.analysis.decided.v1"},
    }
    if idempotency_timeout is not None:
        raw["idempotency"] = {
            "url": "http://127.0.0.1:8100", "timeout_seconds": idempotency_timeout, "lease_seconds": 3600,
        }
    return raw


class HoldBoundsTests(unittest.TestCase):
    def assert_refused(self, raw: dict[str, Any], *fields: str) -> None:
        with self.assertRaises(ConfigurationError) as caught:
            validate_config(raw)
        for field in fields:
            self.assertIn(field, str(caught.exception))

    def test_hold_margin_restated_in_the_loader_equals_the_one_of_the_worker(self) -> None:
        self.assertEqual(loader.HOLD_MARGIN_SECONDS, worker.HOLD_MARGIN_SECONDS)

    def test_first_call_must_fit_in_the_read_lease(self) -> None:
        self.assertEqual(loader.FIRST_CALL_MARGIN_SECONDS, 0.5)
        fields = ("visibility_timeout_seconds", "destination.timeout_seconds")
        for per_input in (False, True):
            with self.subTest(per_input=per_input, idempotency=False):
                validate_config(config(1.5, 2.0, per_input))
                self.assert_refused(config(1.75, 2.0, per_input), *fields)
            with self.subTest(per_input=per_input, idempotency=True):
                validate_config(config(1.0, 2.0, per_input, idempotency_timeout=0.25))
                self.assert_refused(
                    config(1.25, 2.0, per_input, idempotency_timeout=0.25), *fields, "idempotency.timeout_seconds"
                )

    def test_first_call_bound_without_idempotency_ignores_its_timeout(self) -> None:
        validate_config(config(1.5, 2.0))
        self.assert_refused(config(1.5, 2.0, idempotency_timeout=0.25), "idempotency.timeout_seconds")

    def test_largest_extension_bounded_by_the_visibility(self) -> None:
        fields = ("resilience.max_pause_seconds", "visibility_timeout_seconds", "3600")
        for per_input in (False, True):
            for idempotency_timeout in (None, 2):
                with self.subTest(per_input=per_input, idempotency=idempotency_timeout):
                    # A per-input case keeps the global at 3600, so the pause is the smallest accepted.
                    visibility = 3000 if not per_input else 3600 - 0.01
                    pause = 600 if not per_input else 0.01
                    validate_config(config(5, visibility, False, idempotency_timeout, pause))
                    self.assert_refused(config(5, visibility, False, idempotency_timeout, pause + 0.5), *fields)

    def test_largest_extension_counts_the_longest_input_visibility(self) -> None:
        raw = config(5, 3000, max_pause=600)
        raw["transport"]["visibility_timeout_seconds"] = 30
        raw["inputs"][0]["visibility_timeout_seconds"] = 3000
        validate_config(raw)
        raw["inputs"][0]["visibility_timeout_seconds"] = 3000.5
        self.assert_refused(raw, "resilience.max_pause_seconds", "visibility_timeout_seconds")

    def test_largest_extension_bounded_by_the_calls_plus_the_hold_margin(self) -> None:
        fields = ("resilience.max_pause_seconds", "destination.timeout_seconds", "3600")
        for per_input in (False, True):
            with self.subTest(per_input=per_input, idempotency=False):
                raw = config(3000, 3001, max_pause=590)
                if per_input:
                    raw["inputs"][0]["visibility_timeout_seconds"] = 3000.5
                validate_config(raw)
                raw["resilience"]["max_pause_seconds"] = 590.5
                self.assert_refused(raw, *fields)
            with self.subTest(per_input=per_input, idempotency=True):
                raw = config(2990, 3001, idempotency_timeout=5, max_pause=590)
                if per_input:
                    raw["inputs"][0]["visibility_timeout_seconds"] = 3000.5
                validate_config(raw)
                raw["resilience"]["max_pause_seconds"] = 590.5
                self.assert_refused(raw, *fields, "idempotency.timeout_seconds")


if __name__ == "__main__":
    unittest.main()
