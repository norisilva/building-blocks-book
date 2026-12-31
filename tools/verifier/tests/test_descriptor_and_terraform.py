"""R04 (version in the changelog), R07/R08 (meaningful texts), R10 (self reference) and R14 (terraform standard)."""

from __future__ import annotations

from tests.fixtures import PORTABILITY_EXCEPTION, TERRAFORM_FILES, VALID_DESCRIPTOR
from tests.test_structure_and_schema import RuleCase
from verifier.rules import (
    r04_version,
    r07_portability_exception,
    r08_failure_modes,
    r10_uses_existing,
    r14_terraform_customization_standard,
)

WITH_TERRAFORM = {"portability": PORTABILITY_EXCEPTION, "infrastructure": {"terraform": "terraform"}}


class TestR04Version(RuleCase):
    def test_version_listed_in_changelog(self) -> None:
        for heading in ("## 1.0.0", "## [1.0.0] - 2026-01-01", "### v1.0.0 (stable)"):
            with self.subTest(heading=heading):
                self.assertEqual(self.details(r04_version, files={"CHANGELOG.md": f"# Changelog\n\n{heading}\n\n- first\n"}), [])
                self.setUp()

    def test_version_missing_from_changelog(self) -> None:
        changelogs = ("# Changelog\n\n## 0.9.0\n", "# Changelog\n\nreleased 1.0.0 today\n", "## 11.0.0\n", "## 1.0.0-rc.1\n", "## 1.0.01\n")
        for changelog in changelogs:
            with self.subTest(changelog=changelog):
                self.assert_one(self.details(r04_version, files={"CHANGELOG.md": changelog}), "version 1.0.0 has no heading in CHANGELOG.md")
                self.setUp()

    def test_invalid_version_still_reported(self) -> None:
        self.assert_one(self.details(r04_version, descriptor={"version": "1.0"}), "invalid semantic version")


class TestR08FailureModes(RuleCase):
    def test_valid_texts(self) -> None:
        self.assertEqual(self.details(r08_failure_modes), [])

    def test_placeholder_texts_are_rejected(self) -> None:
        cases = {
            "modes": {"modes": ["x"], "isolation": "each request fails alone", "consumer_action": "retry later with backoff"},
            "isolation": {"modes": ["storage unavailable"], "isolation": "TODO", "consumer_action": "retry later with backoff"},
            "consumer_action": {"modes": ["storage unavailable"], "isolation": "each request fails alone", "consumer_action": "n/a   " + " " * 20},
        }
        for field, failure_modes in cases.items():
            with self.subTest(field=field):
                self.assert_one(self.details(r08_failure_modes, descriptor={"failure_modes": failure_modes}), f"failure_modes {field} is missing or shorter than")
                self.setUp()


class TestR07PortabilityException(RuleCase):
    def test_complete_exception(self) -> None:
        self.assertEqual(self.details(r07_portability_exception, files=TERRAFORM_FILES, descriptor=WITH_TERRAFORM), [])

    def test_exception_document_too_short(self) -> None:
        files = {**TERRAFORM_FILES, "terraform/PORTABILITY-EXCEPTION.md": "# Exception\n\nAWS.\n"}
        self.assert_one(self.details(r07_portability_exception, files=files, descriptor=WITH_TERRAFORM), "PORTABILITY-EXCEPTION.md is missing or shorter than")

    def test_exception_metadata_too_short(self) -> None:
        exception = {**PORTABILITY_EXCEPTION["exception"], "exit_cost": "low"}
        descriptor = {**WITH_TERRAFORM, "portability": {**PORTABILITY_EXCEPTION, "exception": exception}}
        self.assert_one(self.details(r07_portability_exception, files=TERRAFORM_FILES, descriptor=descriptor), "portability.exception exit_cost is missing or shorter than")


class TestR10SelfReference(RuleCase):
    def test_block_may_not_use_itself(self) -> None:
        self.assert_one(self.details(r10_uses_existing, descriptor={"uses": [VALID_DESCRIPTOR["name"]]}), "uses references the block itself")


class TestR14Terraform(RuleCase):
    def r14(self, **overrides: str | None) -> list[str]:
        files = {**TERRAFORM_FILES, **{k: v for k, v in overrides.items() if v is not None}}
        for removed in (k for k, v in overrides.items() if v is None):
            del files[removed]
        return self.details(r14_terraform_customization_standard, files=files)

    def test_complete_module(self) -> None:
        self.assertEqual(self.r14(), [])

    def test_empty_required_file(self) -> None:
        self.assert_one(self.r14(**{"terraform/outputs.tf": "  \n"}), "empty file terraform/outputs.tf")

    def test_missing_required_file(self) -> None:
        self.assert_one(self.r14(**{"terraform/versions.tf": None}), "missing file terraform/versions.tf")

    def test_required_variable_only_in_comments(self) -> None:
        commented = (
            '# variable "profile" {}\n// variable "tags" {}\n/* variable "profile" {}\nvariable "tags" {} */\n'
            'variable "name" {\n  description = "not a variable \\"profile\\" {"\n}\n'
        )
        details = self.r14(**{"terraform/variables.tf": commented})
        self.assert_one(details, 'terraform/variables.tf missing variable "profile"')
        self.assert_one(details, 'terraform/variables.tf missing variable "tags"')

    def test_variable_with_flexible_spacing_is_found(self) -> None:
        spaced = 'variable   "profile"{\n}\n  variable "tags" {\n}\n'
        self.assertEqual(self.r14(**{"terraform/variables.tf": spaced}), [])

    def test_tftest_file_is_required(self) -> None:
        self.assert_one(self.r14(**{"terraform/tests/defaults.tftest.hcl": None}), "terraform/tests/ has no *.tftest.hcl")

    def test_empty_tftest_file_does_not_count(self) -> None:
        self.assert_one(self.r14(**{"terraform/tests/defaults.tftest.hcl": "\n"}), "terraform/tests/ has no *.tftest.hcl")
