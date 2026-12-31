"""DynamoDB adapter driven through a fake client that evaluates the real condition expressions."""

from __future__ import annotations

import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from idempotency.adapters.outbound.aws_dynamodb_store import DynamoDbKeyRepository
from idempotency.bootstrap import build_repository
from idempotency.config.loader import validate_config
from idempotency.domain.errors import (
    AlreadyCompletedError,
    KeyNotFoundError,
    OwnerMismatchError,
    StorageConfigurationError,
    StorageUnavailableError,
)
from idempotency.domain.models import KeyStatus

BLOCK_ROOT = Path(__file__).resolve().parents[1]
TABLE = "keys-table"
ATOM = re.compile(r"^(#\w+) (<=|>|=) (:\w+)$")
COMPARISONS = {
    "<=": lambda left, right: left <= right,
    ">": lambda left, right: left > right,
    "=": lambda left, right: left == right,
}


class FakeClientError(Exception):
    """Same shape as botocore.exceptions.ClientError."""

    def __init__(self, code: str, item: dict | None = None) -> None:
        super().__init__(f"An error occurred ({code}) secret-internal-detail")
        self.response: dict = {"Error": {"Code": code}}
        if item is not None:
            self.response["Item"] = item


def _plain(value: dict) -> object:
    return float(value["N"]) if "N" in value else value["S"]


class FakeDynamoClient:
    """Keeps items in a dict and honours ConditionExpression like the real table."""

    def __init__(self, returns_old_item: bool = True) -> None:
        self.items: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.before: dict[str, list] = {}
        self._returns_old_item = returns_old_item

    def put_item(self, **request: object) -> dict:
        key = request["Item"]["key"]["S"]
        self._enter("put_item", request, key)
        self.items[key] = dict(request["Item"])
        return {}

    def update_item(self, **request: object) -> dict:
        key = request["Key"]["key"]["S"]
        self._enter("update_item", request, key)
        names, values = request["ExpressionAttributeNames"], request["ExpressionAttributeValues"]
        assignments = request["UpdateExpression"].removeprefix("SET ").split(", ")
        for assignment in assignments:
            name, value = assignment.split(" = ")
            self.items[key][names[name]] = values[value]
        return {}

    def delete_item(self, **request: object) -> dict:
        key = request["Key"]["key"]["S"]
        self._enter("delete_item", request, key)
        self.items.pop(key, None)
        return {}

    def get_item(self, **request: object) -> dict:
        self._enter("get_item", request, None)
        item = self.items.get(request["Key"]["key"]["S"])
        return {"Item": dict(item)} if item else {}

    def describe_table(self, **request: object) -> dict:
        self._enter("describe_table", request, None)
        return {"Table": {"TableStatus": "ACTIVE"}}

    def _enter(self, operation: str, request: dict, conditional_key: str | None) -> None:
        self.calls.append((operation, request))
        hooks = self.before.get(operation, [])
        if hooks:
            hooks.pop(0)()
        if conditional_key is not None and "ConditionExpression" in request:
            self._check_condition(request, self.items.get(conditional_key))

    def _check_condition(self, request: dict, item: dict | None) -> None:
        alternatives = request["ConditionExpression"].split(" OR ")
        if any(all(self._atom(atom, request, item) for atom in group.split(" AND ")) for group in alternatives):
            return
        wants_old = request.get("ReturnValuesOnConditionCheckFailure") == "ALL_OLD"
        returned = dict(item) if item and wants_old and self._returns_old_item else None
        raise FakeClientError("ConditionalCheckFailedException", returned)

    @staticmethod
    def _atom(atom: str, request: dict, item: dict | None) -> bool:
        names = request["ExpressionAttributeNames"]
        if atom.startswith("attribute_not_exists("):
            return item is None or names[atom[len("attribute_not_exists(") : -1]] not in item
        name, operator, value = ATOM.fullmatch(atom).groups()
        if item is None or names[name] not in item:
            return False
        return COMPARISONS[operator](_plain(item[names[name]]), _plain(request["ExpressionAttributeValues"][value]))


class Clock:
    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def raising(code: str):
    def hook() -> None:
        raise FakeClientError(code)

    return hook


class DynamoDbStoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.client = FakeDynamoClient()
        self.store = DynamoDbKeyRepository(TABLE, clock=self.clock, client=self.client)

    def _requests(self, operation: str) -> list[dict]:
        return [request for name, request in self.client.calls if name == operation]


class TestReserve(DynamoDbStoreCase):
    def test_first_reservation_wins_and_the_second_sees_the_lease(self) -> None:
        first = self.store.reserve("order-1", 30, 600)
        second = self.store.reserve("order-1", 30, 600)
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(second.record.owner, first.record.owner)
        self.assertEqual(second.remaining_seconds, 30)

    def test_the_rejected_put_returns_the_competing_item_without_a_second_read(self) -> None:
        self.store.reserve("order-1", 30, 600)
        self.client.calls.clear()
        self.store.reserve("order-1", 30, 600)
        self.assertEqual(self._requests("put_item")[0]["ReturnValuesOnConditionCheckFailure"], "ALL_OLD")
        self.assertEqual(self._requests("get_item"), [])

    def test_expired_lease_is_taken_over(self) -> None:
        first = self.store.reserve("order-1", 30, 600)
        self.clock.now += 31
        second = self.store.reserve("order-1", 30, 600)
        self.assertTrue(second.created)
        self.assertNotEqual(second.record.owner, first.record.owner)

    def test_put_is_retried_when_the_competing_item_vanished(self) -> None:
        client = FakeDynamoClient(returns_old_item=False)
        store = DynamoDbKeyRepository(TABLE, clock=self.clock, client=client)
        store.reserve("order-1", 30, 600)
        client.before["get_item"] = [client.items.clear]  # the holder releases between the put and the read
        result = store.reserve("order-1", 30, 600)
        self.assertTrue(result.created)

    def test_retry_is_bounded_when_the_item_keeps_vanishing(self) -> None:
        client = FakeDynamoClient(returns_old_item=False)
        store = DynamoDbKeyRepository(TABLE, clock=self.clock, client=client)
        holder = {"key": {"S": "order-1"}, "status": {"S": "in_progress"}, "owner": {"S": "x"},
                  "expires_at": {"N": "2000"}, "retention_seconds": {"N": "600"}}

        def flicker() -> None:
            client.items["order-1"] = dict(holder)

        client.before["put_item"] = [flicker] * 10
        client.before["get_item"] = [client.items.clear] * 10
        with self.assertRaises(StorageUnavailableError):
            store.reserve("order-1", 30, 600)
        self.assertEqual(len([name for name, _ in client.calls if name == "put_item"]), 3)


class TestComplete(DynamoDbStoreCase):
    def test_complete_extends_expiry_to_the_retention(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.assertTrue(self.store.complete("order-1", owner))
        record = self.store.get("order-1")
        self.assertIs(record.status, KeyStatus.COMPLETED)
        self.assertEqual(record.expires_at, 1_600.0)
        self.assertFalse(self.store.complete("order-1", owner))

    def test_condition_guards_owner_status_and_expiry(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.store.complete("order-1", owner)
        request = self._requests("update_item")[0]
        self.assertEqual(request["ConditionExpression"], "#ow = :owner AND #st = :in_progress AND #ttl > :now")
        self.assertEqual(request["ReturnValuesOnConditionCheckFailure"], "ALL_OLD")

    def test_lease_expired_between_read_and_write_is_not_completed(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        # What the table holds when the write lands is already past its expiry.
        self.client.before["update_item"] = [lambda: self.client.items["order-1"].update(expires_at={"N": "1000"})]
        with self.assertRaises(KeyNotFoundError):
            self.store.complete("order-1", owner)
        self.assertEqual(self.client.items["order-1"]["status"], {"S": "in_progress"})

    def test_takeover_between_read_and_write_is_an_owner_mismatch(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.client.before["update_item"] = [lambda: self.client.items["order-1"].update(owner={"S": "someone-else"})]
        with self.assertRaises(OwnerMismatchError):
            self.store.complete("order-1", owner)

    def test_concurrent_completion_by_the_same_owner_reports_no_change(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.client.before["update_item"] = [lambda: self.client.items["order-1"].update(status={"S": "completed"})]
        self.assertFalse(self.store.complete("order-1", owner))

    def test_unknown_and_foreign_keys(self) -> None:
        with self.assertRaises(KeyNotFoundError):
            self.store.complete("missing", "owner")
        self.store.reserve("order-1", 30, 600)
        with self.assertRaises(OwnerMismatchError):
            self.store.complete("order-1", "not-the-owner")


class TestRelease(DynamoDbStoreCase):
    def test_release_frees_the_key(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.assertTrue(self.store.release("order-1", owner))
        self.assertTrue(self.store.reserve("order-1", 30, 600).created)

    def test_condition_guards_owner_status_and_expiry(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.store.release("order-1", owner)
        request = self._requests("delete_item")[0]
        self.assertEqual(request["ConditionExpression"], "#ow = :owner AND #st = :in_progress AND #ttl > :now")

    def test_missing_or_expired_key_reports_nothing_released(self) -> None:
        self.assertFalse(self.store.release("missing", "owner"))
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.clock.now += 31
        self.assertFalse(self.store.release("order-1", owner))
        self.assertIn("order-1", self.client.items)

    def test_completed_key_cannot_be_released(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.store.complete("order-1", owner)
        with self.assertRaises(AlreadyCompletedError):
            self.store.release("order-1", owner)

    def test_foreign_owner_cannot_release(self) -> None:
        self.store.reserve("order-1", 30, 600)
        with self.assertRaises(OwnerMismatchError):
            self.store.release("order-1", "not-the-owner")
        self.assertIn("order-1", self.client.items)


class TestErrorClassification(DynamoDbStoreCase):
    TRANSIENT = ("ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded",
                 "InternalServerError", "ServiceUnavailable")
    CONFIGURATION = ("AccessDeniedException", "ResourceNotFoundException", "ValidationException",
                     "UnrecognizedClientException")

    def _operations(self) -> dict:
        return {
            "put_item": lambda: self.store.reserve("order-1", 30, 600),
            "get_item": lambda: self.store.get("order-1"),
            "delete_item": lambda: self.store.release("order-1", "owner"),
            "describe_table": self.store.check_health,
        }

    def test_throttling_and_server_faults_are_unavailable_but_not_configuration(self) -> None:
        for code in self.TRANSIENT:
            for operation, call in self._operations().items():
                with self.subTest(code=code, operation=operation):
                    self.client.before[operation] = [raising(code)]
                    with self.assertRaises(StorageUnavailableError) as caught:
                        call()
                    self.assertNotIsInstance(caught.exception, StorageConfigurationError)

    def test_access_and_validation_faults_are_configuration_errors(self) -> None:
        for code in self.CONFIGURATION:
            for operation, call in self._operations().items():
                with self.subTest(code=code, operation=operation):
                    self.client.before[operation] = [raising(code)]
                    with self.assertRaises(StorageConfigurationError) as caught:
                        call()
                    self.assertIn(code, str(caught.exception))

    def test_update_failure_is_classified_too(self) -> None:
        owner = self.store.reserve("order-1", 30, 600).record.owner
        self.client.before["update_item"] = [raising("ThrottlingException")]
        with self.assertRaises(StorageUnavailableError):
            self.store.complete("order-1", owner)

    def test_network_failure_without_error_code_is_unavailable(self) -> None:
        def unplug() -> None:
            raise ConnectionError("secret-internal-detail")

        self.client.before["get_item"] = [unplug]
        with self.assertRaises(StorageUnavailableError) as caught:
            self.store.get("order-1")
        self.assertNotIsInstance(caught.exception, StorageConfigurationError)

    def test_provider_message_is_not_copied_into_the_domain_error(self) -> None:
        self.client.before["get_item"] = [raising("ThrottlingException")]
        with self.assertRaises(StorageUnavailableError) as caught:
            self.store.get("order-1")
        self.assertNotIn("secret-internal-detail", str(caught.exception))

    def test_item_written_by_something_else_is_a_configuration_error(self) -> None:
        self.client.items["order-1"] = {"key": {"S": "order-1"}, "expires_at": {"N": "5000"}}
        with self.assertRaises(StorageConfigurationError):
            self.store.get("order-1")

    def test_configuration_error_is_a_storage_unavailable_error(self) -> None:
        self.assertTrue(issubclass(StorageConfigurationError, StorageUnavailableError))


class TestClientConstruction(unittest.TestCase):
    def _build(self, **storage: object) -> dict:
        created: dict = {}
        fake_boto3 = types.ModuleType("boto3")
        fake_boto3.client = lambda service, **kwargs: created.update(service=service, **kwargs) or object()
        config = validate_config({"storage": {"backend": "dynamodb", "dynamodb_table_name": TABLE, **storage}})
        with mock.patch.dict(sys.modules, {"boto3": fake_boto3}):
            build_repository(config)
        return created

    def test_endpoint_alone_never_injects_credentials(self) -> None:
        created = self._build(dynamodb_endpoint_url="http://127.0.0.1:4566")
        self.assertEqual(created["endpoint_url"], "http://127.0.0.1:4566")
        self.assertNotIn("aws_access_key_id", created)
        self.assertNotIn("aws_secret_access_key", created)

    def test_local_emulator_flag_enables_placeholder_credentials(self) -> None:
        created = self._build(dynamodb_endpoint_url="http://127.0.0.1:4566", local_emulator=True)
        self.assertEqual(created["service"], "dynamodb")
        self.assertTrue(created["aws_access_key_id"])
        self.assertTrue(created["aws_secret_access_key"])

    def test_default_uses_the_provider_credential_chain(self) -> None:
        self.assertEqual(self._build(), {"service": "dynamodb", "region_name": "us-east-1"})

    def test_missing_boto3_is_a_configuration_error(self) -> None:
        with mock.patch.dict(sys.modules, {"boto3": None}):
            with self.assertRaises(StorageConfigurationError):
                DynamoDbKeyRepository(TABLE)


class TestOptionalDependencyDeclaration(unittest.TestCase):
    def test_boto3_is_imported_with_a_plain_lazy_statement(self) -> None:
        source = (BLOCK_ROOT / "idempotency/adapters/outbound/aws_dynamodb_store.py").read_text(encoding="utf-8")
        self.assertRegex(source, r"(?m)^ {8,}import boto3$")
        for forbidden in ("importlib", "__import__", "exec(", "eval("):
            self.assertNotIn(forbidden, source)

    def test_block_manifest_declares_boto3_as_optional(self) -> None:
        manifest = json.loads((BLOCK_ROOT / "block.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["optional_dependencies"], ["boto3"])


if __name__ == "__main__":
    unittest.main()
