"""R05: each declared contract is meta-checked by its type and every file under contracts/ is declared."""

from __future__ import annotations

import json
from typing import Any

from tests.fixtures import OPENAPI
from tests.test_structure_and_schema import RuleCase
from verifier.rules import r05_contract_paths

ASYNCAPI: dict[str, Any] = {
    "asyncapi": "3.0.0",
    "info": {"title": "Sample", "version": "1.0.0"},
    "channels": {"out": {"address": "sample.out", "messages": {"done": {"$ref": "#/components/messages/Done"}}}},
    "operations": {"publish": {"action": "send", "channel": {"$ref": "#/channels/out"}}},
    "components": {"messages": {"Done": {"payload": {"type": "object"}}}},
}


def changed(document: dict[str, Any], **top_level: Any) -> dict[str, Any]:
    """A deep copy of ``document`` with the given top-level keys replaced; a value of ``None`` removes the key."""
    copy = json.loads(json.dumps(document))
    for key, value in top_level.items():
        copy.pop(key, None) if value is None else copy.__setitem__(key, value)
    return copy


class ContractCase(RuleCase):
    def r05(self, kind: str, document: Any, extra_files: dict[str, str] | None = None) -> list[str]:
        contracts = [
            {"name": "main", "type": kind, "path": "contracts/main.json"},
            {"name": "api", "type": "openapi", "path": "contracts/openapi.json"},
        ]
        files = {"contracts/main.json": json.dumps(document), **(extra_files or {})}
        return self.details(r05_contract_paths, files=files, descriptor={"contracts": contracts})


class TestR05OpenApi(ContractCase):
    def test_complete_document_passes(self) -> None:
        self.assertEqual(self.r05("openapi", OPENAPI), [])

    def test_version_must_be_3_1(self) -> None:
        for version in ("3.0.3", "2.0", 3.1, None):
            with self.subTest(version=version):
                self.assert_one(self.r05("openapi", changed(OPENAPI, openapi=version)), "openapi must be a 3.1.x version")
                self.setUp()

    def test_info_and_paths_are_required(self) -> None:
        self.assert_one(self.r05("openapi", changed(OPENAPI, info=None)), "info must be an object")
        self.setUp()
        self.assert_one(self.r05("openapi", changed(OPENAPI, paths=[])), "paths must be an object")

    def test_templated_path_declares_its_parameters(self) -> None:
        paths = {"/items/{item_id}/parts/{part}": {"get": {"responses": {"200": {"description": "ok"}}}}}
        details = self.r05("openapi", changed(OPENAPI, paths=paths))
        self.assert_one(details, "get /items/{item_id}/parts/{part} does not declare path parameter 'item_id'")
        self.assert_one(details, "does not declare path parameter 'part'")

    def test_operation_level_parameter_is_accepted(self) -> None:
        operation = {"parameters": [{"name": "item_id", "in": "path"}], "responses": {"200": {"description": "ok"}}}
        self.assertEqual(self.r05("openapi", changed(OPENAPI, paths={"/items/{item_id}": {"get": operation}})), [])

    def test_query_parameter_does_not_count_as_path_parameter(self) -> None:
        operation = {"parameters": [{"name": "item_id", "in": "query"}], "responses": {"200": {"description": "ok"}}}
        details = self.r05("openapi", changed(OPENAPI, paths={"/items/{item_id}": {"get": operation}}))
        self.assert_one(details, "does not declare path parameter 'item_id'")

    def test_every_operation_has_responses(self) -> None:
        for responses in (None, {}, []):
            with self.subTest(responses=responses):
                operation = {} if responses is None else {"responses": responses}
                self.assert_one(self.r05("openapi", changed(OPENAPI, paths={"/items": {"post": operation}})), "post /items has no responses")
                self.setUp()

    def test_local_reference_must_resolve(self) -> None:
        paths = {"/items": {"get": {"responses": {"200": {"$ref": "#/components/responses/Missing"}}}}}
        self.assert_one(self.r05("openapi", changed(OPENAPI, paths=paths)), "unresolved reference '#/components/responses/Missing'")

    def test_document_must_be_an_object(self) -> None:
        self.assert_one(self.r05("openapi", []), "must be a JSON object")

    def test_malformed_members_do_not_crash(self) -> None:
        paths = {"/items/{id}": "nope", "/other": {"get": "nope", "parameters": "nope"}}
        self.assertTrue(self.r05("openapi", changed(OPENAPI, paths=paths)))


class TestR05AsyncApi(ContractCase):
    def test_complete_document_passes(self) -> None:
        self.assertEqual(self.r05("asyncapi", ASYNCAPI), [])

    def test_version_must_be_3(self) -> None:
        self.assert_one(self.r05("asyncapi", changed(ASYNCAPI, asyncapi="2.6.0")), "asyncapi must be a 3.x version")

    def test_channels_and_operations_are_required(self) -> None:
        self.assert_one(self.r05("asyncapi", changed(ASYNCAPI, operations=None)), "operations must be a non-empty object")
        self.setUp()
        self.assert_one(self.r05("asyncapi", changed(ASYNCAPI, channels={})), "channels must be a non-empty object")

    def test_every_message_has_a_payload(self) -> None:
        components = {"messages": {"Done": {"name": "done"}}}
        self.assert_one(self.r05("asyncapi", changed(ASYNCAPI, components=components)), "message 'done' of channel 'out' has no payload")

    def test_channel_without_messages(self) -> None:
        channels = {"out": {"address": "sample.out"}}
        self.assert_one(self.r05("asyncapi", changed(ASYNCAPI, channels=channels)), "channel 'out' declares no messages")

    def test_local_reference_must_resolve(self) -> None:
        operations = {"publish": {"action": "send", "channel": {"$ref": "#/channels/missing"}}}
        self.assert_one(self.r05("asyncapi", changed(ASYNCAPI, operations=operations)), "unresolved reference '#/channels/missing'")


class TestR05JsonSchema(ContractCase):
    def test_valid_schema_passes(self) -> None:
        schema = {"type": "object", "properties": {"type": {"type": ["string", "null"]}, "n": {"items": {"type": "integer"}}}}
        self.assertEqual(self.r05("json-schema", schema), [])

    def test_document_must_be_an_object(self) -> None:
        self.assert_one(self.r05("json-schema", ["object"]), "must be a JSON object")

    def test_invalid_type_keyword_is_located(self) -> None:
        cases = {
            "$.type": {"type": "objeto"},
            "$.properties.port.type": {"type": "object", "properties": {"port": {"type": "int"}}},
            "$.properties.list.items.type": {"properties": {"list": {"items": {"type": ["string", 5]}}}},
            "$.anyOf[1].type": {"anyOf": [{"type": "string"}, {"type": {}}]},
            "$.$defs.id.type": {"$defs": {"id": {"type": "uuid"}}},
            "$.additionalProperties.type": {"additionalProperties": {"type": "float"}},
        }
        for location, schema in cases.items():
            with self.subTest(location=location):
                self.assert_one(self.r05("json-schema", schema), f"{location} is not a valid JSON Schema type")
                self.setUp()

    def test_configuration_schema_is_checked_even_when_not_listed_as_contract(self) -> None:
        bad = json.dumps({"type": "dict"})
        self.assert_one(self.details(r05_contract_paths, files={"contracts/config.schema.json": bad}), "$.type is not a valid JSON Schema type")


class TestR05DeclaredFiles(ContractCase):
    def test_default_fixture_passes(self) -> None:
        self.assertEqual(self.details(r05_contract_paths), [])

    def test_undeclared_file_under_contracts(self) -> None:
        details = self.r05("openapi", OPENAPI, {"contracts/legacy/old.yaml": "openapi: 3.0.0\n"})
        self.assert_one(details, "contracts/legacy/old.yaml is not declared in block.json")

    def test_declared_paths_are_compared_normalized(self) -> None:
        contracts = [{"name": "api", "type": "openapi", "path": "./contracts/openapi.json"}]
        self.assertEqual(self.details(r05_contract_paths, descriptor={"contracts": contracts}), [])

    def test_unknown_contract_type_is_only_parsed(self) -> None:
        self.assertEqual(self.r05("mcp", {"tools": []}), [])
