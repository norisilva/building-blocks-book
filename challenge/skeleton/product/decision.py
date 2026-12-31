"""Business decision function to be implemented by the reader."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str


def decide(order: dict) -> Decision:
    """Implement the rules from challenge/RULES.md."""
    raise NotImplementedError("Write decide() in challenge/skeleton/product/decision.py")
