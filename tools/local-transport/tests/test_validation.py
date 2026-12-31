"""CloudEvents validation on publish, strict subscription payload and method handling."""

from __future__ import annotations

import http.client
import json
import socket
import unittest
from urllib.parse import quote

from tests.support import MESSAGES, SUBSCRIPTION, HttpServerTestCase, problem_code, sample_event


class TestCloudEventValidation(HttpServerTestCase):
    def test_optional_attributes_with_wrong_type_or_format_are_rejected(self) -> None:
        cases = (
            ("time", "yesterday"), ("time", "2026-02-30T10:00:00Z"), ("time", "2026-01-02"), ("time", 1),
            ("time", "2026-01-02T03:04:05"), ("receivedat", 1), ("receivedat", "soon"),
            ("subject", 1), ("datacontenttype", 1), ("dataschema", []), ("correlationid", None),
            ("traceparent", []), ("sourceid", 1), ("sourcetopic", 1),
            ("deliveries", "1"), ("deliveries", True), ("deliveries", 1.5), ("deliveries", 0),
            ("dedupverified", "yes"), ("dedupverified", 1),
        )
        for attribute, value in cases:
            with self.subTest(attribute=attribute, value=value):
                response = self.call("POST", MESSAGES, sample_event(**{attribute: value}))
                self.assertEqual(problem_code(response), (400, "invalid-event"))
                self.assertIn(attribute, response[1]["detail"])

    def test_extension_names_follow_the_cloudevents_naming_rule(self) -> None:
        for name in ("Correlation", "trace_parent", "trace-parent", "x" * 21, "", "ação"):
            with self.subTest(name=name):
                response = self.call("POST", MESSAGES, sample_event(**{name: "v"}))
                self.assertEqual(problem_code(response), (400, "invalid-event"))

    def test_required_attributes_must_be_non_empty_strings(self) -> None:
        for attribute in ("specversion", "id", "source", "type"):
            for value in (None, "", 1):
                with self.subTest(attribute=attribute, value=value):
                    response = self.call("POST", MESSAGES, sample_event(**{attribute: value}))
                    self.assertEqual(problem_code(response), (400, "invalid-event"))

    def test_valid_optional_attributes_and_free_extensions_are_accepted(self) -> None:
        for moment in ("2026-01-02T03:04:05Z", "2026-01-02T03:04:05.123456789-03:00", "2016-12-31T23:59:60Z"):
            with self.subTest(moment=moment):
                event = sample_event(
                    time=moment, receivedat=moment, subject="s", correlationid="c", traceparent="t",
                    sourceid="i", sourcetopic="orders.a", deliveries=2, dedupverified=True,
                    a2345678901234567890=1, data_base64="aGk=",
                )
                del event["data"]  # CloudEvents 1.0 allows data or data_base64, never both
                self.assertEqual(self.call("POST", MESSAGES, event)[0], 202)

    def test_data_together_with_data_base64_is_rejected(self) -> None:
        for data in ({"order_id": "x"}, None, ""):
            with self.subTest(data=data):
                response = self.call("POST", MESSAGES, sample_event(data=data, data_base64="aGk="))
                self.assertEqual(problem_code(response), (400, "invalid-event"))
                self.assertIn("data_base64", response[1]["detail"])
        self.assertEqual(self.call("GET", "/v1/topics")[1]["topics"], [])

    def test_data_base64_that_is_not_base64_is_rejected(self) -> None:
        for value in ("!!!", "aGk", "aGk=\n", "a GK=", "aGk==", "=", "\u00e1\u00e1\u00e1="):
            with self.subTest(value=value):
                event = sample_event(data_base64=value)
                del event["data"]
                response = self.call("POST", MESSAGES, event)
                self.assertEqual(problem_code(response), (400, "invalid-event"))
                self.assertIn("data_base64", response[1]["detail"])

    def test_data_base64_alone_is_accepted_when_it_decodes(self) -> None:
        for value in ("", "aGk=", "aGVsbG8=", "+/8="):
            with self.subTest(value=value):
                event = sample_event(data_base64=value)
                del event["data"]
                self.assertEqual(self.call("POST", MESSAGES, event)[0], 202)

    def test_event_without_optional_attributes_is_accepted(self) -> None:
        minimal = {"specversion": "1.0", "id": "m-1", "source": "urn:s", "type": "t.v1"}
        self.assertEqual(self.call("POST", MESSAGES, minimal)[0], 202)


class TestAckReceipts(HttpServerTestCase):
    def test_a_receipt_repeated_in_one_ack_is_confirmed_once_and_not_unknown(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        self.call("POST", MESSAGES, sample_event())
        receipt = self.call("POST", SUBSCRIPTION + "/reads", {"max": 1})[1]["messages"][0]["receipt"]
        answer = self.call("POST", SUBSCRIPTION + "/acks", {"receipts": [receipt, receipt, "bogus", "bogus"]})
        self.assertEqual(answer[1], {"acked": [receipt], "unknown": ["bogus"]})


class TestSubscriptionPayload(HttpServerTestCase):
    def test_unknown_field_is_rejected_and_nothing_is_stored(self) -> None:
        response = self.call("PUT", SUBSCRIPTION, {"max_deliveries": 3, "max_deliverys": 9})
        self.assertEqual(problem_code(response), (422, "invalid-parameter"))
        self.assertIn("max_deliverys", response[1]["detail"])
        self.assertEqual(self.call("GET", "/v1/topics")[1], {"topics": []})

    def test_known_fields_are_accepted(self) -> None:
        status, body, _ = self.call("PUT", SUBSCRIPTION, {"max_deliveries": 3, "visibility_timeout_seconds": 2})
        self.assertEqual((status, body["max_deliveries"], body["visibility_timeout_seconds"]), (201, 3, 2.0))

    def test_literal_null_body_is_not_an_absent_body(self) -> None:
        for method, path in (("PUT", SUBSCRIPTION), ("POST", SUBSCRIPTION + "/reads")):
            with self.subTest(path=path):
                self.assertEqual(problem_code(self.call(method, path, b"null")), (400, "malformed-body"))
        self.assertEqual(self.call("GET", "/v1/topics")[1], {"topics": []})

    def test_non_object_body_has_the_same_answer_on_every_route(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        for action in ("reads", "acks", "nacks", "extensions"):
            for body in (b"[]", b"null", b"0", b'"receipts"'):
                with self.subTest(action=action, body=body):
                    response = self.call("POST", f"{SUBSCRIPTION}/{action}", body)
                    self.assertEqual(problem_code(response), (400, "malformed-body"))

    def test_empty_body_still_means_defaults(self) -> None:
        status, body, _ = self.call("PUT", SUBSCRIPTION)
        self.assertEqual((status, body["max_deliveries"]), (201, 5))
        self.assertEqual(self.call("POST", SUBSCRIPTION + "/reads")[1], {"messages": []})


class TestMalformedNumbers(HttpServerTestCase):
    """Numbers outside the JSON body: only a short run of ASCII digits is a number."""

    HOSTILE = ("\u00b2", "\u0663", "9" * 5000, "1" * 19, "-1", "+1", " 1", "1.0")

    def _with_content_length(self, raw_length: bytes) -> tuple[int, dict]:
        """Sends the header bytes untouched, which no HTTP client library agrees to do."""
        request = b"POST " + MESSAGES.encode() + b" HTTP/1.1\r\nHost: t\r\nContent-Length: " + raw_length
        with socket.create_connection(("127.0.0.1", self.port), timeout=15) as connection:
            connection.sendall(request + b"\r\n\r\n")
            answer = b"".join(iter(lambda: connection.recv(65536), b""))
        head, _, body = answer.partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(body)

    def test_requeue_position_that_is_not_a_plain_integer_is_an_invalid_parameter(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        for position in self.HOSTILE:
            with self.subTest(position=position[:20]):
                response = self.call("POST", f"{SUBSCRIPTION}/dlq/{quote(position, safe='')}/requeue")
                self.assertEqual(problem_code(response), (422, "invalid-parameter"))

    def test_dlq_max_that_is_not_a_plain_integer_is_an_invalid_parameter(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        for maximum in self.HOSTILE:
            with self.subTest(maximum=maximum[:20]):
                response = self.call("GET", f"{SUBSCRIPTION}/dlq?max={quote(maximum, safe='')}")
                self.assertEqual(problem_code(response), (422, "invalid-parameter"))

    def test_content_length_that_is_not_a_plain_integer_is_a_malformed_body(self) -> None:
        for raw_length in (b"\xb2", b"9" * 5000, b"1" * 19, b"-1", b"+1", b"1.0", b"abc"):
            with self.subTest(raw_length=raw_length[:20]):
                status, problem = self._with_content_length(raw_length)
                self.assertEqual((status, problem["type"].rpartition(":")[2]), (400, "malformed-body"))

    def test_largest_accepted_position_is_simply_not_found(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        response = self.call("POST", f"{SUBSCRIPTION}/dlq/{'9' * 18}/requeue")
        self.assertEqual(problem_code(response), (404, "not-found"))

    def test_plain_numbers_keep_working(self) -> None:
        self.call("PUT", SUBSCRIPTION)
        self.assertEqual(self.call("GET", SUBSCRIPTION + "/dlq?max=007")[0], 200)
        self.assertEqual(self.call("GET", SUBSCRIPTION + "/dlq?max=500")[0], 200)
        self.assertEqual(problem_code(self.call("GET", SUBSCRIPTION + "/dlq?max=501")), (422, "invalid-parameter"))


class TestMethodNotAllowed(HttpServerTestCase):
    def _raw(self, method: str, path: str) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        self.addCleanup(connection.close)
        connection.request(method, path)
        response = connection.getresponse()
        headers = {name.lower(): value for name, value in response.getheaders()}
        return response.status, headers, response.read()

    def test_known_route_with_wrong_method_answers_405_with_allow(self) -> None:
        cases = (
            ("POST", "/health", "GET"), ("DELETE", "/health", "GET"), ("PATCH", "/v1/topics", "GET"),
            ("GET", MESSAGES, "POST"), ("PUT", MESSAGES, "POST"),
            ("GET", SUBSCRIPTION, "PUT"), ("DELETE", SUBSCRIPTION, "PUT"),
            ("GET", SUBSCRIPTION + "/reads", "POST"), ("PUT", SUBSCRIPTION + "/acks", "POST"),
            ("GET", SUBSCRIPTION + "/nacks", "POST"), ("GET", SUBSCRIPTION + "/extensions", "POST"),
            ("POST", SUBSCRIPTION + "/dlq", "GET"),
            ("GET", SUBSCRIPTION + "/dlq/1/requeue", "POST"), ("OPTIONS", "/health", "GET"),
            ("BREW", "/health", "GET"),
        )
        for method, path, allow in cases:
            with self.subTest(method=method, path=path):
                status, headers, body = self._raw(method, path)
                self.assertEqual((status, headers.get("allow")), (405, allow))
                self.assertEqual(headers["content-type"], "application/problem+json")
                self.assertIn(b"urn:tool:local-transport:error:method-not-allowed", body)

    def test_head_answers_405_without_a_body(self) -> None:
        status, headers, body = self._raw("HEAD", "/health")
        self.assertEqual((status, headers.get("allow"), body), (405, "GET", b""))

    def test_unknown_route_answers_404_whatever_the_method(self) -> None:
        for method in ("GET", "POST", "DELETE", "BREW"):
            with self.subTest(method=method):
                status, headers, body = self._raw(method, "/v1/nothing")
                self.assertEqual(status, 404)
                self.assertIn(b"urn:tool:local-transport:error:not-found", body)


if __name__ == "__main__":
    unittest.main()
