"""Reference solution implementing challenge/RULES.md."""

from __future__ import annotations

from dataclasses import dataclass

GENERAL_LIMIT_CENTS = 100_000
CHANNEL_LIMITS_CENTS = {"channel-c": 50_000}


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str


def decide(order: dict) -> Decision:
    amount = order["amount_cents"]
    if amount == 0:
        return Decision(approved=False, reason="zero amount")
    if amount > GENERAL_LIMIT_CENTS:
        return Decision(approved=False, reason="amount above limit")
    if amount > CHANNEL_LIMITS_CENTS.get(order["origin_channel"], GENERAL_LIMIT_CENTS):
        return Decision(approved=False, reason="amount above channel limit")
    return Decision(approved=True, reason="within limit")
