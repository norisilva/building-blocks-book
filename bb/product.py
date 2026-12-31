"""Generates a runnable product (package, configs, templates) wired to the building blocks."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

PRODUCT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
GENERATED_PARTS = ("product", "config")
LOCAL_TRANSPORT = {"url": "http://127.0.0.1:8090", "max_deliveries": 5, "visibility_timeout_seconds": 30}
POLLING = {"max_messages": 10, "wait_seconds": 0.2}
RESILIENCE = {"backoff_strategy": "exponential", "initial_pause_seconds": 0.2, "max_pause_seconds": 2.0}


def init_product(target_dir: Path, product_name: str, force: bool = False) -> Path:
    if not PRODUCT_NAME_RE.fullmatch(product_name):
        raise ValueError("Product name must be 2 to 31 lowercase letters, digits or hyphens, starting with a letter.")
    existing = [part for part in GENERATED_PARTS if (target_dir / part).exists()]
    if existing and not force:
        raise FileExistsError(f"{target_dir} already has {', '.join(existing)}; pass --force to regenerate")
    for part in GENERATED_PARTS:
        shutil.rmtree(target_dir / part, ignore_errors=True)
        shutil.copytree(TEMPLATES_DIR / part, target_dir / part, ignore=shutil.ignore_patterns("__pycache__"))
    for block, config in _block_configs(product_name).items():
        text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        (target_dir / "config" / f"{block}.json").write_text(text, encoding="utf-8")
    return target_dir


def _block_configs(name: str) -> dict[str, dict[str, Any]]:
    decided_topic = f"{name}.decided"
    return {
        "ingestion": _ingestion_config(name, decided_topic),
        "distributor": _distributor_config(name, decided_topic),
        "communication": _communication_config(name, decided_topic),
    }


def _ingestion_config(name: str, decided_topic: str) -> dict[str, Any]:
    return {
        "subscription": f"{name}-product",
        "transport": LOCAL_TRANSPORT,
        "inputs": [
            {
                "topic": f"{name}.requests",
                "event_type": f"example.{name}.requested.v1",
                "subject": "$.id",
                "mapping": {
                    "request_id": "$.id",
                    "contact": {"email": {"$path": "$.email", "$default": None}},
                },
            }
        ],
        "destination": {
            "url": "http://127.0.0.1:8200/v1/events",
            "health_url": "http://127.0.0.1:8200/health",
            "timeout_seconds": 5,
        },
        "output": {"topic": decided_topic, "event_type": f"example.{name}.decided.v1", "on_no_subscriber": "reject"},
        "idempotency": {
            "url": "http://127.0.0.1:8120",
            "lease_seconds": 60,
            "retention_seconds": 86400,
            "timeout_seconds": 2,
            "on_unavailable": "fail_closed",
        },
        "polling": POLLING,
        "resilience": RESILIENCE,
    }


def _distributor_config(name: str, decided_topic: str) -> dict[str, Any]:
    return {
        "subscription": f"{name}-distributor",
        "transport": LOCAL_TRANSPORT,
        "source": {"topic": decided_topic},
        "targets": [
            {
                "name": "analytics",
                "topic": f"{name}.analytics",
                "event_type": f"example.{name}.recorded.v1",
                "mapping": {
                    "request_id": "$.request_id",
                    "decision": "$.decision",
                    "reason": {"$path": "$.reason", "$default": None},
                    "decided_at": "@.time",
                },
            }
        ],
        "polling": POLLING,
        "resilience": RESILIENCE,
    }


def _communication_config(name: str, decided_topic: str) -> dict[str, Any]:
    return {
        "subscription": f"{name}-communication",
        "transport": LOCAL_TRANSPORT,
        "source": {"topic": decided_topic},
        "output": {
            "topic": f"{name}.dispatches",
            "event_type": f"example.{name}.communication.requested.v1",
            "on_no_subscriber": "reject",
        },
        "templates_dir": "templates",
        "match_strategy": "first_match",
        "channels": {"email": {"recipient_path": "$.contact.email", "format": "subject_and_body"}},
        "rules": [
            {"when": {"path": "$.decision", "eq": "accepted"}, "template": "request-accepted", "channels": ["email"]}
        ],
        "polling": POLLING,
        "resilience": RESILIENCE,
    }
