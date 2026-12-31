"""Checks that what the documents state matches the repository."""
import json
import re
import unittest

from tests import prose

GUIDES = {
    "en": prose.DOCS_ROOT / "en",
    "pt-br": prose.DOCS_ROOT / "pt-br",
}
ROOT_DOCUMENTS = [
    prose.REPO_ROOT / "README.md",
    prose.REPO_ROOT / "README.pt-BR.md",
    prose.REPO_ROOT / "CLAUDE.md",
]
EVENTS_DIR = prose.DOCS_ROOT / "en" / "events"

_BB_COMMAND = re.compile(r"python -m bb ([a-z-]+)([^`\n]*)")
_FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
_SUBPARSER = re.compile(r"(\w+) = sub\.add_parser\(\"([a-z-]+)\"")
_ARGUMENT = re.compile(r"(\w+)\.add_argument\(\s*\"(--[a-z-]+)\"")
_HARD_CODED_COUNT = re.compile(r"\b\d+\s+(?:variables|variáveis|tests|testes)\b")


def cli_flags_by_command():
    source = prose.read(prose.REPO_ROOT / "bb" / "__main__.py")
    commands = {variable: name for variable, name in _SUBPARSER.findall(source)}
    flags = {name: set() for name in commands.values()}
    for variable, flag in _ARGUMENT.findall(source):
        if variable in commands:
            flags[commands[variable]].add(flag)
    return flags


def all_documents():
    return prose.english_documents() + prose.portuguese_documents() + [ROOT_DOCUMENTS[2]]


class CommandLineTest(unittest.TestCase):
    def test_documented_bb_commands_and_flags_exist_in_the_cli(self):
        known = cli_flags_by_command()
        self.assertIn("init-product", known)
        for path in all_documents():
            for command, arguments in _BB_COMMAND.findall(prose.read(path)):
                with self.subTest(document=path.name, command=command):
                    self.assertIn(command, known)
                    self.assertEqual(set(), set(_FLAG.findall(arguments)) - known[command])

    def test_both_golden_paths_show_the_locale_flag(self):
        for language, folder in GUIDES.items():
            with self.subTest(language=language):
                self.assertIn("--locale pt-BR", prose.read(folder / "golden-path.md"))


class GoldenPathContractTest(unittest.TestCase):
    REQUIRED = [
        "python -m product",
        "`GET /health`",
        '"message": "listening"',
        "`PRODUCT_HOST`",
        "`PRODUCT_PORT`",
        "`TF_CMD`",
        "`AWS_REGION`",
        "`AWS_ENDPOINT_URL`",
        "bb up --dir",
    ]
    WORKING_DIRECTORY = {"en": "repository root", "pt-br": "raiz do repositório"}

    def test_golden_path_documents_the_product_contract_and_the_environment(self):
        for language, folder in GUIDES.items():
            text = prose.read(folder / "golden-path.md")
            for fragment in self.REQUIRED + [self.WORKING_DIRECTORY[language]]:
                with self.subTest(language=language, fragment=fragment):
                    self.assertIn(fragment, text)

    def test_every_block_process_variable_is_documented(self):
        for language, folder in GUIDES.items():
            text = prose.read(folder / "golden-path.md")
            for prefix in ("CATALOG", "INGESTION", "IDEMPOTENCY", "DISTRIBUTOR", "COMMUNICATION", "TRANSPORT"):
                with self.subTest(language=language, prefix=prefix):
                    self.assertIn(f"`{prefix}_", text)


class RunLocallyTest(unittest.TestCase):
    REQUIRED = [
        "/v1/topics/demo.requests/messages",
        "example.demo.requested.v1",
        "`inputs[0].topic`",
        "`config/ingestion.json`",
        "`local-transport`",
        "`GET /v1/topics`",
        "`demo.decided`",
        "Ctrl+C",
        "`workdir`",
    ]
    REMOVAL = {"en": "is removed", "pt-br": "é removida"}

    def test_golden_path_shows_how_to_publish_observe_and_stop(self):
        for language, folder in GUIDES.items():
            text = prose.read(folder / "golden-path.md")
            for fragment in self.REQUIRED + [self.REMOVAL[language]]:
                with self.subTest(language=language, fragment=fragment):
                    self.assertIn(fragment, text)

    def test_sample_topic_and_type_are_the_ones_init_product_generates(self):
        generator = prose.read(prose.REPO_ROOT / "bb" / "product.py")
        for fragment in ('f"{name}.requests"', 'f"{name}.decided"', 'f"example.{name}.requested.v1"'):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, generator)


class CustomizationGuideTest(unittest.TestCase):
    def test_dynamic_routing_names_the_allow_list_property(self):
        for language, folder in GUIDES.items():
            with self.subTest(language=language):
                self.assertIn("`allowed_topics`", prose.read(folder / "customization-guide.md"))

    def test_fifo_is_mentioned_only_as_not_supported(self):
        statements = {"en": "FIFO queues are not supported", "pt-br": "Filas FIFO não são suportadas"}
        for language, folder in GUIDES.items():
            with self.subTest(language=language):
                text = prose.read(folder / "customization-guide.md")
                self.assertIn(statements[language], text)
                self.assertEqual(1, text.count("FIFO"))


class TransportContractTest(unittest.TestCase):
    def test_every_route_of_the_local_transport_is_listed(self):
        openapi = prose.REPO_ROOT / "tools" / "local-transport" / "contracts" / "openapi.json"
        routes = json.loads(prose.read(openapi))["paths"]
        for language, folder in GUIDES.items():
            text = prose.read(folder / "transport-contract.md")
            for route in routes:
                with self.subTest(language=language, route=route):
                    self.assertIn(route, text)

    def test_a_receipt_no_longer_leased_in_an_extension_is_not_an_error(self):
        for language, folder in GUIDES.items():
            with self.subTest(language=language):
                self.assertRegex(prose.read(folder / "transport-contract.md"), r"`acks`, `nacks` (or|ou) `extensions`")

    def test_error_format_is_documented(self):
        for language, folder in GUIDES.items():
            text = prose.read(folder / "transport-contract.md")
            for fragment in ("RFC 9457", "application/problem+json", "413", "405"):
                with self.subTest(language=language, fragment=fragment):
                    self.assertIn(fragment, text)


class ClaimsTest(unittest.TestCase):
    def test_no_hard_coded_variable_or_test_counts(self):
        for path in all_documents():
            with self.subTest(document=path.name):
                self.assertEqual([], _HARD_CODED_COUNT.findall(prose.read(path)))

    def test_no_claim_about_an_emulator_the_repository_does_not_use(self):
        for path in all_documents():
            with self.subTest(document=path.name):
                self.assertNotIn("localstack", prose.read(path).lower())

    def test_fitness_function_count_matches_the_verifier(self):
        rules = prose.read(prose.REPO_ROOT / "tools" / "verifier" / "verifier" / "rules.py")
        registered = len(set(re.findall(r"^def (r\d\d)_", rules, re.MULTILINE)))
        for path in all_documents():
            for claimed in re.findall(r"\b(\d+) (?:Architectural )?Fitness Functions", prose.read(path)):
                with self.subTest(document=path.name):
                    self.assertEqual(registered, int(claimed))

    def test_golden_paths_say_what_verify_proves_and_does_not(self):
        expectations = {
            "en": ("static", "does not run"),
            "pt-br": ("estática", "não executa"),
        }
        for language, fragments in expectations.items():
            text = prose.read(GUIDES[language] / "golden-path.md")
            for fragment in fragments:
                with self.subTest(language=language, fragment=fragment):
                    self.assertIn(fragment, text)

    def test_golden_paths_state_the_limits_of_each_proof(self):
        expectations = {
            "en": (
                "accidental coupling", "deliberate obfuscation", "conservative static budget",
                "not a guarantee", "trusted input", "boundary", "far from", "drawn", "not for every possible amount",
                "--timeout", "tools/verifier/README.md",
            ),
            "pt-br": (
                "acoplamento acidental", "ofuscação deliberada", "orçamento estático conservador",
                "não uma garantia", "entrada confiável", "limite", "distantes", "sorteados", "não em todo valor possível",
                "--timeout", "tools/verifier/README.pt-BR.md",
            ),
        }
        for language, fragments in expectations.items():
            text = prose.read(GUIDES[language] / "golden-path.md")
            for fragment in fragments:
                with self.subTest(language=language, fragment=fragment):
                    self.assertIn(fragment, text)


class EventSchemasTest(unittest.TestCase):
    CLOUDEVENTS_EXTENSIONS = [
        "correlationid", "traceparent", "sourcetopic", "sourceid", "receivedat", "deliveries", "dedupverified",
    ]

    def schema(self, name):
        return json.loads(prose.read(EVENTS_DIR / f"{name}.schema.json"))

    def test_contact_declares_the_device_id_used_by_the_examples(self):
        for name in ("example.analysis.requested.v1", "example.analysis.decided.v1"):
            with self.subTest(schema=name):
                contact = self.schema(name)["properties"]["contact"]
                self.assertEqual(["string", "null"], contact["properties"]["device_id"]["type"])
                self.assertNotIn("device_id", contact["required"])

    def test_recorded_event_allows_the_null_reason_the_mapping_can_produce(self):
        recorded = self.schema("example.analysis.recorded.v1")
        self.assertEqual(["string", "null"], recorded["properties"]["reason"]["type"])
        self.assertFalse(recorded["additionalProperties"])
        self.assertNotIn("contact", recorded["properties"])

    def test_every_derived_event_has_a_schema_linked_from_both_languages(self):
        names = sorted(path.name for path in EVENTS_DIR.glob("*.schema.json"))
        self.assertEqual(5, len(names))
        for language, folder in GUIDES.items():
            text = prose.read(folder / "events-contract.md")
            for name in names:
                with self.subTest(language=language, schema=name):
                    self.assertIn(f"events/{name})", text)

    def test_cloudevents_extensions_are_documented(self):
        for language, folder in GUIDES.items():
            text = prose.read(folder / "events-contract.md")
            for extension in self.CLOUDEVENTS_EXTENSIONS:
                with self.subTest(language=language, extension=extension):
                    self.assertIn(f"`{extension}`", text)


if __name__ == "__main__":
    unittest.main()
