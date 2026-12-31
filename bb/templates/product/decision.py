"""Business decision of the product. Replace the stub with the real rule."""

from __future__ import annotations


def decide(request: dict) -> dict:
    """Receive the canonical request built by ingestion and return the fields to add to it."""
    return {"decision": "accepted", "reason": "default stub decision"}
