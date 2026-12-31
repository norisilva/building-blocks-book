"""Lease extension: a consumer keeps a message it is still working on without spending a delivery."""

from __future__ import annotations

import unittest

from tests.support import MESSAGES, SUBSCRIPTION, HttpServerTestCase, problem_code, sample_event
from tests.test_edge_cases import StoreTestCase

EXTENSIONS = SUBSCRIPTION + "/extensions"


class TestStoreExtension(StoreTestCase):
    """The subscription of the fixture has a 10 s lease and 3 deliveries."""

    def setUp(self) -> None:
        super().setUp()
        self.store.publish("orders.a", sample_event("evt-1"))
        self.receipt = self.read_one()["receipt"]

    def extend(self, receipts: list[str], seconds: float = 30) -> dict[str, list[str]]:
        return self.store.extend("orders.a", "sub-a", receipts, seconds)

    def test_extended_lease_is_not_redelivered_before_the_new_deadline(self) -> None:
        self.clock.advance(5)
        self.assertEqual(self.extend([self.receipt]), {"extended": [self.receipt], "expired": []})
        self.clock.advance(29)
        self.assertEqual(self.store.read("orders.a", "sub-a"), [])

    def test_extended_lease_is_redelivered_after_the_new_deadline(self) -> None:
        self.extend([self.receipt])
        self.clock.advance(30)
        redelivered = self.read_one()
        self.assertEqual((redelivered["event"]["id"], redelivered["deliveries"]), ("evt-1", 2))
        self.assertNotEqual(redelivered["receipt"], self.receipt)

    def test_new_deadline_counts_from_now_and_may_shorten_the_lease(self) -> None:
        self.extend([self.receipt], 2)
        self.clock.advance(2)
        self.assertEqual(self.read_one()["deliveries"], 2)

    def test_extension_keeps_the_delivery_count(self) -> None:
        for _ in range(5):
            self.clock.advance(9)
            self.assertEqual(self.extend([self.receipt], 10)["extended"], [self.receipt])
        self.clock.advance(10)
        self.assertEqual(self.read_one()["deliveries"], 2)
        self.assertEqual(self.store.list_dlq("orders.a", "sub-a"), [])

    def test_ack_with_the_same_receipt_works_after_an_extension(self) -> None:
        self.extend([self.receipt])
        self.clock.advance(20)
        self.assertEqual(self.store.ack("orders.a", "sub-a", [self.receipt])["acked"], [self.receipt])
        self.clock.advance(60)
        self.assertEqual(self.store.read("orders.a", "sub-a"), [])

    def test_nack_with_the_same_receipt_works_after_an_extension(self) -> None:
        self.extend([self.receipt])
        self.clock.advance(20)
        self.assertEqual(self.store.nack("orders.a", "sub-a", [self.receipt])["nacked"], [self.receipt])
        self.assertEqual(self.read_one()["deliveries"], 2)

    def test_expired_receipt_is_not_revived(self) -> None:
        self.clock.advance(10)
        self.assertEqual(self.extend([self.receipt]), {"extended": [], "expired": [self.receipt]})
        self.assertEqual(self.read_one()["deliveries"], 2)

    def test_unknown_acked_and_dead_receipts_are_expired(self) -> None:
        self.store.publish("orders.a", sample_event("evt-2"))
        self.store.publish("orders.a", sample_event("evt-3"))
        dead, alive = self.read_one()["receipt"], self.read_one()["receipt"]
        self.store.ack("orders.a", "sub-a", [self.receipt])
        self.store.nack("orders.a", "sub-a", [dead], permanent=True, reason="poison")
        result = self.extend([self.receipt, dead, "rcpt-unknown", alive])
        self.assertEqual(result, {"extended": [alive], "expired": [self.receipt, dead, "rcpt-unknown"]})
        self.assertEqual(len(self.store.list_dlq("orders.a", "sub-a")), 1)

    def test_receipt_of_another_subscription_is_expired(self) -> None:
        self.store.subscribe("orders.a", "sub-b")
        result = self.store.extend("orders.a", "sub-b", [self.receipt], 30)
        self.assertEqual(result, {"extended": [], "expired": [self.receipt]})

    def test_extension_survives_a_restart(self) -> None:
        self.extend([self.receipt])
        reopened = type(self.store)(self.db_path, clock=self.clock)
        self.clock.advance(29)
        self.assertEqual(reopened.read("orders.a", "sub-a"), [])


class TestExtensionRoute(HttpServerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.call("PUT", SUBSCRIPTION, {"max_deliveries": 3, "visibility_timeout_seconds": 0.2})
        self.call("POST", MESSAGES, sample_event("evt-1"))
        self.receipt = self.read_all()[0]["receipt"]

    def read_all(self, wait_seconds: float = 0) -> list[dict]:
        return self.call("POST", SUBSCRIPTION + "/reads", {"wait_seconds": wait_seconds})[1]["messages"]

    def extend(self, body: object) -> tuple[int, object, dict[str, str]]:
        return self.call("POST", EXTENSIONS, body)

    def test_extension_answers_extended_and_expired_and_holds_the_message(self) -> None:
        status, body, _ = self.extend({"receipts": [self.receipt, "rcpt-unknown"], "visibility_timeout_seconds": 30})
        self.assertEqual((status, body), (200, {"extended": [self.receipt], "expired": ["rcpt-unknown"]}))
        self.assertEqual(self.read_all(wait_seconds=0.5), [])
        self.assertEqual(self.call("POST", SUBSCRIPTION + "/acks", {"receipts": [self.receipt]})[1]["acked"], [self.receipt])

    def test_extension_does_not_spend_a_delivery(self) -> None:
        self.extend({"receipts": [self.receipt], "visibility_timeout_seconds": 0.1})
        redelivered = self.read_all(wait_seconds=2)
        self.assertEqual([message["deliveries"] for message in redelivered], [2])

    def test_receipt_repeated_in_one_call_counts_once(self) -> None:
        _, body, _ = self.extend({"receipts": [self.receipt, self.receipt], "visibility_timeout_seconds": 5})
        self.assertEqual(body, {"extended": [self.receipt], "expired": []})

    def test_empty_receipt_list_extends_nothing(self) -> None:
        status, body, _ = self.extend({"receipts": [], "visibility_timeout_seconds": 5})
        self.assertEqual((status, body), (200, {"extended": [], "expired": []}))

    def test_bounds_of_the_timeout_are_accepted(self) -> None:
        for timeout in (1, 3600, 3600.0, 0.001):
            with self.subTest(timeout=timeout):
                status, body, _ = self.extend({"receipts": [self.receipt], "visibility_timeout_seconds": timeout})
                self.assertEqual((status, body["extended"]), (200, [self.receipt]))

    def test_invalid_fields_answer_invalid_parameter_and_change_nothing(self) -> None:
        valid = {"receipts": [self.receipt], "visibility_timeout_seconds": 30}
        cases = (
            ("receipts", None), ("receipts", "rcpt-1"), ("receipts", {"a": 1}), ("receipts", [1]),
            ("receipts", [self.receipt, None]),
            ("visibility_timeout_seconds", 0), ("visibility_timeout_seconds", -1),
            ("visibility_timeout_seconds", 3600.001), ("visibility_timeout_seconds", 1e300),
            ("visibility_timeout_seconds", "30"), ("visibility_timeout_seconds", True),
            ("visibility_timeout_seconds", None), ("visibility_timeout_seconds", [30]),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                response = self.extend({**valid, field: value})
                self.assertEqual(problem_code(response), (422, "invalid-parameter"))
                self.assertIn(field, response[1]["detail"])
        self.assertEqual([message["deliveries"] for message in self.read_all(wait_seconds=2)], [2])

    def test_missing_fields_answer_invalid_parameter(self) -> None:
        for body, field in (
            ({"visibility_timeout_seconds": 30}, "receipts"),
            ({"receipts": [self.receipt]}, "visibility_timeout_seconds"),
            ({}, "receipts"),
        ):
            with self.subTest(body=body):
                response = self.extend(body)
                self.assertEqual(problem_code(response), (422, "invalid-parameter"))
                self.assertIn(field, response[1]["detail"])

    def test_body_that_is_absent_or_not_an_object_is_malformed(self) -> None:
        for body in (None, b"", b"[]", b"null", b"0", b"{not json"):
            with self.subTest(body=body):
                self.assertEqual(problem_code(self.extend(body)), (400, "malformed-body"))

    def test_invalid_name_and_unknown_subscription_answer_like_the_other_routes(self) -> None:
        valid = {"receipts": [], "visibility_timeout_seconds": 30}
        invalid_name = self.call("POST", "/v1/topics/UPPER/subscriptions/sub-a/extensions", valid)
        self.assertEqual(problem_code(invalid_name), (400, "invalid-name"))
        absent = self.call("POST", "/v1/topics/orders.a/subscriptions/absent/extensions", valid)
        self.assertEqual(problem_code(absent), (404, "not-found"))

    def test_other_methods_answer_405_with_allow(self) -> None:
        for method in ("GET", "PUT", "DELETE"):
            with self.subTest(method=method):
                response = self.call(method, EXTENSIONS)
                self.assertEqual(problem_code(response), (405, "method-not-allowed"))
                self.assertEqual(response[2]["allow"], "POST")


if __name__ == "__main__":
    unittest.main()
