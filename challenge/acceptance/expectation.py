"""Expected results of the challenge, derived from RULES.md and from the events that were published."""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

GENERAL_LIMIT_CENTS = 100_000
CHANNEL_C_LIMIT_CENTS = 50_000
RULES: tuple[tuple[Callable[[int, str], bool], str, str], ...] = (
    (lambda amount, channel: amount == 0, "rejected", "zero amount"),
    (lambda amount, channel: amount > GENERAL_LIMIT_CENTS, "rejected", "amount above limit"),
    (
        lambda amount, channel: channel == "channel-c" and amount > CHANNEL_C_LIMIT_CENTS,
        "rejected",
        "amount above channel limit",
    ),
    (lambda amount, channel: True, "approved", "within limit"),
)
BOUNDARY_AMOUNTS = {
    "channel-a": (0, 1, GENERAL_LIMIT_CENTS, GENERAL_LIMIT_CENTS + 1),
    "channel-b": (0, 1, GENERAL_LIMIT_CENTS, GENERAL_LIMIT_CENTS + 1),
    "channel-c": (0, 1, CHANNEL_C_LIMIT_CENTS, CHANNEL_C_LIMIT_CENTS + 1),
}
FAR_AMOUNTS = {
    "channel-a": (GENERAL_LIMIT_CENTS * 3 // 4, GENERAL_LIMIT_CENTS * 2, GENERAL_LIMIT_CENTS * 10),
    "channel-b": (GENERAL_LIMIT_CENTS * 3 // 4, GENERAL_LIMIT_CENTS * 2, GENERAL_LIMIT_CENTS * 10),
    "channel-c": (
        CHANNEL_C_LIMIT_CENTS // 2,
        CHANNEL_C_LIMIT_CENTS * 3 // 2,
        CHANNEL_C_LIMIT_CENTS * 2,
        CHANNEL_C_LIMIT_CENTS * 10,
    ),
}
DRAWN_BANDS = (
    (2, CHANNEL_C_LIMIT_CENTS - 1),
    (CHANNEL_C_LIMIT_CENTS + 2, GENERAL_LIMIT_CENTS - 1),
    (GENERAL_LIMIT_CENTS + 2, GENERAL_LIMIT_CENTS * 10),
)
DISPATCH_PLAN = {
    "approved": ("analysis-approved", (("whatsapp", "phone"), ("email", "email"))),
    "rejected": ("analysis-rejected", (("sms", "phone"), ("email", "email"))),
}
ACCOUNTED_DECISION = "approved"


@dataclass(frozen=True)
class Order:
    order_id: str
    amount_cents: int
    origin_channel: str
    email: str | None
    phone: str | None


@dataclass(frozen=True)
class Expectation:
    received: int
    analytics: tuple[tuple[str, str, str], ...]
    accounting: tuple[tuple[str, int], ...]
    dispatches: tuple[tuple[str, str, str], ...]
    dead_letters: dict[str, tuple[str, ...]]


@dataclass
class Observed:
    analytics: list[tuple[Any, ...]] = field(default_factory=list)
    accounting: list[tuple[Any, ...]] = field(default_factory=list)
    dispatches: list[tuple[Any, ...]] = field(default_factory=list)
    dead_letters: dict[str, list[str]] = field(default_factory=dict)


def expected_outcome(amount_cents: int, origin_channel: str) -> tuple[str, str]:
    for matches, decision, reason in RULES:
        if matches(amount_cents, origin_channel):
            return decision, reason
    raise AssertionError("the last rule matches every order")


def drawn_amounts(seed: int) -> dict[str, tuple[int, ...]]:
    """One amount per channel inside each band between the limits; the same seed gives the same amounts."""
    rng = random.Random(seed)
    return {channel: tuple(rng.randint(low, high) for low, high in DRAWN_BANDS) for channel in BOUNDARY_AMOUNTS}


def probe_amounts(seed: int) -> dict[str, tuple[int, ...]]:
    """Every amount asked directly to the product: on the limits, far from them and drawn from the seed."""
    drawn = drawn_amounts(seed)
    return {channel: BOUNDARY_AMOUNTS[channel] + FAR_AMOUNTS[channel] + drawn[channel] for channel in BOUNDARY_AMOUNTS}


def _dig(data: Any, *keys: str) -> Any:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


_FIELD_PATHS = {
    "orders.channel-a": {
        "order_id": ("order", "id"),
        "amount_cents": ("order", "amount"),
        "email": ("customer", "email"),
        "phone": ("customer", "mobile"),
    },
    "orders.channel-b": {
        "order_id": ("number",),
        "amount_cents": ("total_cents",),
        "email": ("email",),
        "phone": ("phone",),
    },
    "orders.channel-c": {
        "order_id": ("request", "code"),
        "amount_cents": ("request", "summary", "total"),
        "email": ("applicant", "channels", "email-address"),
        "phone": ("applicant", "channels", "telephone"),
    },
}


def read_order(topic: str, event: dict[str, Any]) -> Order | None:
    """Returns the canonical order of a raw channel event, or None when a required field is missing."""
    values = {name: _dig(event.get("data"), *path) for name, path in _FIELD_PATHS[topic].items()}
    if values["order_id"] is None or values["amount_cents"] is None:
        return None
    return Order(origin_channel=topic.partition(".")[2], **values)


def _nest(path: tuple[str, ...], value: Any) -> dict[str, Any]:
    nested: Any = value
    for key in reversed(path):
        nested = {key: nested}
    return nested


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def _boundary_event(topic: str, amount_cents: int) -> dict[str, Any]:
    channel = topic.partition(".")[2]
    code = f"{channel}-{amount_cents}"
    values = {
        "order_id": f"hidden-{code}",
        "amount_cents": amount_cents,
        "email": f"hidden-{code}@example.com",
        "phone": "+0000000999",
    }
    data: dict[str, Any] = {}
    for name, path in _FIELD_PATHS[topic].items():
        _merge(data, _nest(path, values[name]))
    return {
        "specversion": "1.0",
        "id": f"hidden-event-{code}",
        "source": f"urn:system:{channel}",
        "type": f"example.{channel}.order.received.v1",
        "time": "2030-01-15T13:00:00Z",
        "datacontenttype": "application/json",
        "data": data,
    }


def boundary_events() -> dict[str, list[dict[str, Any]]]:
    """Orders on every limit of RULES.md; they exist only in the harness, never in the sample files."""
    return {
        f"orders.{channel}": [_boundary_event(f"orders.{channel}", amount) for amount in amounts]
        for channel, amounts in BOUNDARY_AMOUNTS.items()
    }


def hidden_events() -> dict[str, list[dict[str, Any]]]:
    """Boundary orders followed by orders far from every limit; none of them is in the sample files."""
    return {
        f"orders.{channel}": [
            _boundary_event(f"orders.{channel}", amount) for amount in BOUNDARY_AMOUNTS[channel] + FAR_AMOUNTS[channel]
        ]
        for channel in BOUNDARY_AMOUNTS
    }


def load_samples(samples_dir: Path) -> dict[str, list[dict[str, Any]]]:
    return {
        path.stem.replace("-", ".", 1): json.loads(path.read_text(encoding="utf-8-sig"))
        for path in sorted(samples_dir.glob("*.json"))
    }


def _first_deliveries(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for event in events:
        unique.setdefault(event["id"], event)
    return list(unique.values())


def build_expectation(events_by_topic: dict[str, list[dict[str, Any]]]) -> Expectation:
    analytics, accounting, dispatches = [], [], []
    dead_letters: dict[str, tuple[str, ...]] = {}
    for topic, events in events_by_topic.items():
        poison = []
        for event in _first_deliveries(events):
            order = read_order(topic, event)
            if order is None:
                poison.append(event["id"])
                continue
            decision, reason = expected_outcome(order.amount_cents, order.origin_channel)
            analytics.append((order.order_id, decision, reason))
            if decision == ACCOUNTED_DECISION:
                accounting.append((order.order_id, order.amount_cents))
            dispatches.extend(_expected_dispatches(order, decision))
        if poison:
            dead_letters[topic] = tuple(poison)
    return Expectation(
        received=sum(len(events) for events in events_by_topic.values()),
        analytics=tuple(analytics),
        accounting=tuple(accounting),
        dispatches=tuple(dispatches),
        dead_letters=dead_letters,
    )


def _expected_dispatches(order: Order, decision: str) -> list[tuple[str, str, str]]:
    template, channels = DISPATCH_PLAN[decision]
    return [
        (order.order_id, channel, template)
        for channel, contact_field in channels
        if getattr(order, contact_field) is not None
    ]


def _compare(label: str, expected: Iterable[Any], observed: Iterable[Any]) -> list[str]:
    wanted, got = Counter(expected), Counter(observed)
    missing = [f"missing {label} {item}" for item in sorted((wanted - got).elements(), key=repr)]
    extra = [f"unexpected {label} {item}" for item in sorted((got - wanted).elements(), key=repr)]
    return missing + extra


def differences(expected: Expectation, observed: Observed) -> list[str]:
    """One line per result that is missing, duplicated or different from RULES.md."""
    problems = _compare("analytics event (order_id, decision, reason)", expected.analytics, observed.analytics)
    problems += _compare("accounting entry (reference, amount_cents)", expected.accounting, observed.accounting)
    problems += _compare("dispatch (order_id, channel, template)", expected.dispatches, observed.dispatches)
    for topic in sorted(set(expected.dead_letters) | set(observed.dead_letters)):
        problems += _compare(
            f"dead letter id on {topic}", expected.dead_letters.get(topic, ()), observed.dead_letters.get(topic, ())
        )
    return problems
