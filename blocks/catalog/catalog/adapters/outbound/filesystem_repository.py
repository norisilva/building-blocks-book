"""Filesystem implementation of CatalogRepository loading block.json descriptors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from catalog.adapters.outbound.json_schema import schema_violations
from catalog.domain.errors import InvalidDescriptorError
from catalog.domain.models import CatalogEntry, CatalogSnapshot, RejectedDescriptor

CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"
MAX_REPORTED_VIOLATIONS = 3


class FilesystemCatalogRepository:
    def __init__(self, roots: tuple[Path, ...]) -> None:
        self._roots = roots

    def load_snapshot(self) -> CatalogSnapshot:
        schema = self._read_json(CONTRACTS_DIR / "block.schema.json")
        required = tuple(schema["required"])
        allowed_shapes = tuple(schema["properties"]["shape"]["enum"])
        allowed_statuses = tuple(schema["properties"]["status"]["enum"])
        allowed_contract_types = tuple(schema["properties"]["contracts"]["items"]["properties"]["type"]["enum"])

        entries: dict[str, CatalogEntry] = {}
        rejected: list[RejectedDescriptor] = []

        for root in self._roots:
            if not root.is_dir():
                rejected.append(RejectedDescriptor(str(root), "root directory does not exist", root.name))
                continue
            for subdir in sorted(root.iterdir()):
                if not subdir.is_dir() or subdir.name.startswith("."):
                    continue
                descriptor_path = subdir / "block.json"
                if not descriptor_path.is_file():
                    continue
                try:
                    descriptor = self._read_json(descriptor_path)
                    self._validate_descriptor(
                        descriptor,
                        subdir,
                        required,
                        allowed_shapes,
                        allowed_statuses,
                        allowed_contract_types,
                    )
                    self._validate_against_schema(descriptor, schema)
                    name = descriptor["name"]
                    if name in entries:
                        raise InvalidDescriptorError("duplicate block name")
                    entries[name] = CatalogEntry(name=name, descriptor=descriptor, block_dir=subdir)
                except (InvalidDescriptorError, OSError, ValueError) as exc:
                    published = f"{subdir.name}/{descriptor_path.name}"
                    rejected.append(RejectedDescriptor(str(descriptor_path), str(exc), published))

        return CatalogSnapshot(entries=entries, rejected=rejected, allowed_shapes=allowed_shapes)

    def read_contract(self, block_dir: Path, relative_path: str) -> dict[str, Any]:
        target = (block_dir / relative_path).resolve()
        if not target.is_relative_to(block_dir.resolve()):
            raise ValueError("contract path escapes block directory")
        data = self._read_json(target)
        if not isinstance(data, dict):
            raise ValueError("contract must be a JSON object")
        return data

    @staticmethod
    def _read_json(path: Path) -> Any:
        """Return the strict JSON document in path; every content defect is a ValueError naming it."""
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("file is not utf-8 text") from None
        except json.JSONDecodeError as exc:
            raise ValueError(f"file is not valid JSON: {exc}") from None
        except RecursionError:
            raise ValueError("JSON document is nested too deeply") from None
        except ValueError:
            raise ValueError("JSON document holds a value outside strict JSON (NaN, Infinity, lone surrogate)") from None
        return data

    @staticmethod
    def _validate_against_schema(descriptor: dict[str, Any], schema: dict[str, Any]) -> None:
        """Refuse what block.schema.json refuses, so nothing of the wrong shape reaches a response or the search."""
        violations = schema_violations(descriptor, schema)
        if not violations:
            return
        reported = "; ".join(violations[:MAX_REPORTED_VIOLATIONS])
        hidden = len(violations) - MAX_REPORTED_VIOLATIONS
        suffix = f"; and {hidden} more" if hidden > 0 else ""
        raise InvalidDescriptorError(f"descriptor violates block.schema.json: {reported}{suffix}")

    @staticmethod
    def _validate_descriptor(
        descriptor: Any,
        block_dir: Path,
        required: tuple[str, ...],
        allowed_shapes: tuple[str, ...],
        allowed_statuses: tuple[str, ...],
        allowed_types: tuple[str, ...],
    ) -> None:
        if not isinstance(descriptor, dict):
            raise InvalidDescriptorError("descriptor must be a JSON object")
        missing = [field for field in required if field not in descriptor]
        if missing:
            raise InvalidDescriptorError(f"missing required fields {', '.join(missing)}")
        if descriptor["name"] != block_dir.name:
            raise InvalidDescriptorError("descriptor name differs from directory name")
        if descriptor["shape"] not in allowed_shapes:
            raise InvalidDescriptorError("invalid block shape")
        if descriptor["status"] not in allowed_statuses:
            raise InvalidDescriptorError("invalid block status")
        contracts = descriptor.get("contracts")
        if not isinstance(contracts, list) or not contracts:
            raise InvalidDescriptorError("contracts must be a non-empty list")
        seen_names: set[str] = set()
        for item in contracts:
            if not isinstance(item, dict) or not {"name", "type", "path"}.issubset(item):
                raise InvalidDescriptorError("contract item missing name, type, or path")
            for field in ("name", "path"):
                if not isinstance(item[field], str) or not item[field]:
                    raise InvalidDescriptorError(f"contract {field} must be a non-empty string")
            if item["type"] not in allowed_types:
                raise InvalidDescriptorError("invalid contract type")
            if item["name"] in seen_names:
                raise InvalidDescriptorError("duplicate contract name")
            target = (block_dir / item["path"]).resolve()
            if not target.is_relative_to(block_dir.resolve()):
                raise InvalidDescriptorError("contract path escapes block directory")
            seen_names.add(item["name"])
