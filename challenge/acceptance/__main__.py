"""End-to-end acceptance runner verifying the content of the complete challenge flow and failure resilience."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
for entry in (str(REPO_ROOT), str(Path(__file__).resolve().parent)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from expectation import (  # noqa: E402
    Expectation,
    Observed,
    build_expectation,
    differences,
    expected_outcome,
    hidden_events,
    load_samples,
    probe_amounts,
)
from runtime.environment import PROCESS_ORDER, EnvironmentError, LocalEnvironment, http_json  # noqa: E402

FAILURE_EXIT = 1
USAGE_EXIT = 2
PRODUCT_SUBSCRIPTION = "orders-analysis-product"
DRAIN_TIMEOUT_SECONDS = 20.0
SETTLE_SECONDS = 0.3
STORAGE_RETRY_SECONDS = 10.0
STORAGE_RETRY_PAUSE_SECONDS = 0.2
STORAGE_UNAVAILABLE = "storage-unavailable"
LOG_TAIL_LINES = 5
MAX_REPORTED_DIFFERENCES = 10
SEED_VARIABLE = "CHALLENGE_PROBE_SEED"
MAX_SEED = 2**32
SEED_TEXT = re.compile(r"[0-9]{1,10}")
SEED_ECHO_CHARS = 40


class AcceptanceFailure(Exception):
    """The solution under test produced a result different from RULES.md."""


class UsageError(Exception):
    """The command line points to something that cannot be tested."""


class ProductLog:
    """Keeps the last log lines of the product so a failure can show them."""

    def __init__(self) -> None:
        self._lines: deque[str] = deque(maxlen=50)

    def collect(self, process: str, line: str) -> None:
        if process == "product":
            self._lines.append(line)

    def tail(self) -> str:
        return summarize_log(self._lines)


def summarize_log(lines: Any) -> str:
    """Last meaningful log lines, without the stack frames of a Python traceback."""
    meaningful = [line for line in lines if line.strip() and not line.startswith((" ", "\t", "Traceback"))]
    return " | ".join(meaningful[-LOG_TAIL_LINES:]) or "no log output"


def _transport_json(method: str, url: str, *rest: Any) -> dict[str, Any]:
    """Calls the transport, retrying for a bounded time the 503 it answers when its storage is briefly busy.

    The transport rolls the call back before answering storage-unavailable, so repeating it is safe.
    Any other error, and a storage that stays unavailable, reach the caller unchanged.
    """
    deadline = time.monotonic() + STORAGE_RETRY_SECONDS
    while True:
        try:
            return http_json(method, url, *rest)
        except urllib.error.HTTPError as err:
            if err.code != 503 or time.monotonic() >= deadline:
                raise
            with err:
                problem = _problem_type(err.read())
            if not problem.endswith(STORAGE_UNAVAILABLE):
                raise
        time.sleep(STORAGE_RETRY_PAUSE_SECONDS)


def _read_batch(transport: str, topic: str, wait_seconds: float) -> list[dict[str, Any]]:
    base = f"{transport}/v1/topics/{topic}/subscriptions/audit"
    messages = _transport_json("POST", f"{base}/reads", {"max": 100, "wait_seconds": wait_seconds}).get("messages", [])
    if messages:
        _transport_json("POST", f"{base}/acks", {"receipts": [message["receipt"] for message in messages]})
    return [message["event"] for message in messages]


def _drain_topic(transport: str, topic: str, expected: int, timeout: float = DRAIN_TIMEOUT_SECONDS) -> list[dict]:
    """Reads until the expected count arrives, then once more so duplicates and extras are seen."""
    deadline = time.monotonic() + timeout
    collected: list[dict] = []
    while len(collected) < expected and time.monotonic() < deadline:
        collected.extend(_read_batch(transport, topic, 0.2))
    collected.extend(_read_batch(transport, topic, SETTLE_SECONDS))
    return collected


def _dead_letter_ids(transport: str, topic: str, expected: int, timeout: float = DRAIN_TIMEOUT_SECONDS) -> list[str]:
    deadline = time.monotonic() + timeout
    url = f"{transport}/v1/topics/{topic}/subscriptions/{PRODUCT_SUBSCRIPTION}/dlq"
    while True:
        items = _transport_json("GET", url).get("dead_letters", [])
        if len(items) >= expected or time.monotonic() >= deadline:
            return [item["event"]["id"] for item in items]
        time.sleep(0.1)


def _analytics_rows(events: list[dict]) -> list[tuple[Any, ...]]:
    return [(e["data"].get("order_id"), e["data"].get("decision"), e["data"].get("reason")) for e in events]


def _accounting_rows(events: list[dict]) -> list[tuple[Any, ...]]:
    return [(e["data"].get("reference"), e["data"].get("amount_cents")) for e in events]


def _dispatch_rows(events: list[dict]) -> list[tuple[Any, ...]]:
    return [(e.get("subject"), e["data"].get("channel"), e["data"].get("template")) for e in events]


def _observe(transport: str, expected: Expectation, topics: list[str]) -> Observed:
    return Observed(
        analytics=_analytics_rows(_drain_topic(transport, "analytics.events", len(expected.analytics))),
        accounting=_accounting_rows(_drain_topic(transport, "accounting.entries", len(expected.accounting))),
        dispatches=_dispatch_rows(_drain_topic(transport, "communications.dispatches", len(expected.dispatches))),
        dead_letters={
            topic: ids
            for topic in topics
            if (ids := _dead_letter_ids(transport, topic, len(expected.dead_letters.get(topic, ()))))
        },
    )


def _require_equal(expected: Expectation, observed: Observed, context: str) -> None:
    problems = differences(expected, observed)
    if problems:
        shown = "; ".join(problems[:MAX_REPORTED_DIFFERENCES])
        raise AcceptanceFailure(f"{context} - {len(problems)} differences from RULES.md - {shown}")


def _publish(transport: str, events_by_topic: dict[str, list[dict[str, Any]]]) -> None:
    for topic, events in events_by_topic.items():
        for event in events:
            _transport_json("POST", f"{transport}/v1/topics/{topic}/messages", event, "application/cloudevents+json")


def _all_events() -> dict[str, list[dict[str, Any]]]:
    events = load_samples(REPO_ROOT / "challenge/samples")
    for topic, hidden in hidden_events().items():
        events.setdefault(topic, []).extend(hidden)
    return events


def _ask_product(product_url: str, amount_cents: int, channel: str) -> tuple[Any, Any]:
    order = {
        "order_id": f"probe-{channel}-{amount_cents}",
        "amount_cents": amount_cents,
        "origin_channel": channel,
        "contact": {"email": None, "phone": None},
    }
    event = {
        "specversion": "1.0",
        "id": order["order_id"],
        "source": "urn:challenge:acceptance",
        "type": "example.analysis.requested.v1",
        "data": order,
    }
    try:
        answer = http_json("POST", f"{product_url}/v1/events", event)
    except urllib.error.HTTPError as err:
        with err:
            problem = _problem_type(err.read())
        raise AcceptanceFailure(f"product answered HTTP {err.code} ({problem}) to a valid order") from None
    return answer.get("decision"), answer.get("reason")


def _problem_type(raw: bytes) -> str:
    try:
        return str(json.loads(raw).get("type", "no problem type"))
    except (ValueError, AttributeError):
        return "no problem type"


def _probe_product(product_url: str, log: ProductLog, seed: int) -> None:
    """Asks the product amounts on, far from and between the limits of RULES.md before the slower end-to-end run."""
    try:
        for channel, amounts in probe_amounts(seed).items():
            for amount in amounts:
                _require_decision(product_url, amount, channel)
    except AcceptanceFailure as err:
        raise AcceptanceFailure(f"{err} - probe seed {seed} - product log - {log.tail()}") from None


def _require_decision(product_url: str, amount_cents: int, channel: str) -> None:
    expected, got = expected_outcome(amount_cents, channel), _ask_product(product_url, amount_cents, channel)
    if got != expected:
        raise AcceptanceFailure(
            f"order with amount_cents {amount_cents} on {channel} - expected {expected}, product decided {got}"
        )


@contextmanager
def _stack(challenge_dir: Path, decision_file: Path | None, seed: int) -> Iterator[LocalEnvironment]:
    """Starts the product first, proves its decisions, then starts the blocks around it."""
    log = ProductLog()
    later = tuple(name for name in PROCESS_ORDER[1:] if name != "product")
    try:
        with LocalEnvironment(challenge_dir, decision_file=decision_file, on_log=log.collect, deferred=later) as env:
            _probe_product(env.urls["product"], log, seed)
            for name in later:
                env.start(name)
            yield env
    except EnvironmentError as err:
        raise AcceptanceFailure(f"stack did not start - {summarize_log(str(err).splitlines())}") from None


def run_happy_path(challenge_dir: Path, decision_file: Path | None, seed: int) -> None:
    events = _all_events()
    expected = build_expectation(events)
    with _stack(challenge_dir, decision_file, seed) as env:
        transport = env.urls["local-transport"]
        _publish(transport, events)
        _require_equal(expected, _observe(transport, expected, list(events)), "complete flow")
    dead = sum(len(ids) for ids in expected.dead_letters.values())
    probed = sum(len(amounts) for amounts in probe_amounts(seed).values())
    print(f"ok - product probed directly ({probed} orders, seed {seed})")
    print(
        f"ok - complete flow verified ({expected.received} in, {len(expected.analytics)} decided, "
        f"{len(expected.accounting)} accounting, {len(expected.analytics)} analytics, "
        f"{len(expected.dispatches)} dispatches, {dead} DLQ)"
    )


def run_failure_resilience(challenge_dir: Path, decision_file: Path | None, seed: int) -> None:
    events = _all_events()
    expected = build_expectation(events)
    with _stack(challenge_dir, decision_file, seed) as env:
        transport = env.urls["local-transport"]
        env.stop("distributor")
        _publish(transport, events)

        dispatches = _dispatch_rows(_drain_topic(transport, "communications.dispatches", len(expected.dispatches)))
        early_accounting = _drain_topic(transport, "accounting.entries", 1, timeout=1.0)
        if early_accounting:
            raise AcceptanceFailure(f"{len(early_accounting)} accounting entries while the distributor was stopped")

        env.start("distributor")
        observed = _observe(transport, expected, list(events))
        observed.dispatches = dispatches + observed.dispatches
        _require_equal(expected, observed, "distributor stopped and restarted")
    print("ok - failure isolation and recovery verified (distributor stopped and restarted)")


def _checked_paths(args: argparse.Namespace) -> tuple[Path, Path | None]:
    challenge = Path(args.challenge)
    for part in ("product", "config"):
        if not (challenge / part).is_dir():
            raise UsageError(f"challenge directory has no {part} folder: {challenge}")
    decision = Path(args.decision) if args.decision else None
    if decision is not None and not decision.is_file():
        raise UsageError(f"decision file not found: {decision}")
    return challenge, decision


def _resolve_seed(flag: str | None) -> int:
    """The --seed flag wins over the environment variable; without both, a new seed is drawn for this run."""
    text, origin = (flag, "--seed") if flag is not None else (os.environ.get(SEED_VARIABLE), SEED_VARIABLE)
    if text is None:
        return random.SystemRandom().randrange(MAX_SEED)
    # The length is bounded before int(): a very long digit string makes int() raise instead of returning.
    if SEED_TEXT.fullmatch(text) is None or int(text) >= MAX_SEED:
        raise UsageError(f"{origin} must be an integer from 0 to {MAX_SEED - 1}: {_shortened(text)}")
    return int(text)


def _shortened(text: str) -> str:
    """A rejected value is echoed in one short line, whatever its size."""
    if len(text) <= SEED_ECHO_CHARS:
        return repr(text)
    return f"{text[:SEED_ECHO_CHARS]!r}... ({len(text)} characters)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run end-to-end challenge acceptance tests.")
    parser.add_argument("--challenge", default=str(REPO_ROOT / "challenge/skeleton"))
    parser.add_argument("--decision", default=None)
    parser.add_argument("--with-failures", action="store_true")
    parser.add_argument("--seed", default=None, help=f"seed of the drawn probe amounts (or {SEED_VARIABLE})")
    args = parser.parse_args(argv)

    try:
        challenge, decision = _checked_paths(args)
        seed = _resolve_seed(args.seed)
        run_happy_path(challenge, decision, seed)
        if args.with_failures:
            run_failure_resilience(challenge, decision, seed)
    except UsageError as err:
        print(f"acceptance failed - {err}")
        return USAGE_EXIT
    except AcceptanceFailure as err:
        print(f"acceptance failed - {err}")
        return FAILURE_EXIT
    except OSError as err:
        print(f"acceptance failed - stack became unreachable - {err}")
        return FAILURE_EXIT
    print("acceptance passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
