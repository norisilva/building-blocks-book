"""Ingestion worker orchestrating domain builder, resilience state machine, and outbound ports."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any

from ingestion.domain.cloudevents import CloudEventBuilder
from ingestion.domain.errors import (
    DestinationRejectedError,
    DestinationUnavailableError,
    IdempotencyError,
    IdempotencyRejectedError,
    IdempotencyUnavailableError,
    MappingError,
    PermanentTransportError,
    SubscriptionMissingError,
    TransportConfigurationError,
    TransportError,
)
from ingestion.domain.mapper import MISSING, extract_path
from ingestion.domain.resilience import ResilienceStateMachine
from ingestion.domain.specification import matches_specification
from ingestion.ports.outbound import (
    DestinationPort,
    EventTransportPort,
    IdempotencyPort,
    LeaseState,
    LeaseTicket,
    StructuredLogger,
)

NO_SUBSCRIBER = "no_subscriber"
KEY_REJECTED = "idempotency_rejected"
NON_DEPENDENCY_CAUSES = {NO_SUBSCRIBER, KEY_REJECTED}
HOLD_MARGIN_SECONDS = 10.0
LEASE_HELD = "held"
LEASE_EXPIRED = "expired"
LEASE_FAILED = "failed"


class TemporaryFailure(Exception):
    """Failure that pauses the worker; ``delay_seconds`` is set once the pause was already entered."""

    def __init__(self, dependency: str, detail: str, topic: str | None = None) -> None:
        super().__init__(f"{dependency} {detail}")
        self.dependency = dependency
        self.topic = topic
        self.delay_seconds: float | None = None


class IngestionWorker:
    """Strictly decoupled worker receiving all external collaborators through typed Ports."""

    def __init__(
        self,
        config: dict[str, Any],
        transport: EventTransportPort,
        destination: DestinationPort,
        idempotency: IdempotencyPort | None,
        state: ResilienceStateMachine,
        logger: StructuredLogger,
        sleep_fn=None,
        clock=lambda: datetime.now(timezone.utc),
    ) -> None:
        self._config = config
        self._transport = transport
        self._destination = destination
        self._idempotency = idempotency
        self._state = state
        self._logger = logger
        self._stop_requested = threading.Event()
        self._sleep = sleep_fn or self._stop_requested.wait
        self._clock = clock
        self._subscription = config["subscription"]
        self._builder = CloudEventBuilder(self._subscription)
        if self._idempotency is not None:
            self._state.register_dependency("idempotency")

    def stop(self) -> None:
        """Requests the loop to end; a pause in progress is interrupted."""
        self._stop_requested.set()

    def run_forever(self) -> None:
        while not self._stopping and not self._safe_step(self.prepare):
            pass
        while not self._stopping:
            self._safe_step(self.poll_once)

    @property
    def _stopping(self) -> bool:
        return self._stop_requested.is_set()

    def _safe_step(self, fn) -> bool:
        try:
            fn()
            return True
        except Exception as exc:
            self._logger.log("error", "unexpected worker failure", error_type=type(exc).__name__)
            delay = self._state.enter_pause()
            self._sleep(delay)
            self._state.exit_pause()
            return False

    def prepare(self) -> None:
        while not self._stopping:
            try:
                for inp in self._config["inputs"]:
                    self._subscribe_input(inp)
                break
            except TransportError as exc:
                self._state.set_dependency("transport", False)
                level = "error" if isinstance(exc, TransportConfigurationError) else "warn"
                self._logger.log(level, "subscription failed", detail=str(exc))
                delay = self._state.enter_pause()
                self._sleep(delay)
        if self._stopping:
            return
        self._state.set_dependency("transport", True)
        self._state.mark_ready()

    def _subscribe_input(self, inp: dict[str, Any]) -> None:
        tr = self._config["transport"]
        max_del = inp.get("max_deliveries", tr["max_deliveries"])
        vis = inp.get("visibility_timeout_seconds", tr["visibility_timeout_seconds"])
        self._transport.subscribe(inp["topic"], max_del, vis)

    def poll_once(self) -> None:
        try:
            any_read = False
            for inp in self._config["inputs"]:
                if self._process_input(inp):
                    any_read = True
        except TemporaryFailure as failure:
            self._pause(failure)
            return
        if not any_read:
            self._sleep(self._config["polling"]["wait_seconds"])

    def _process_input(self, inp: dict[str, Any]) -> bool:
        topic = inp["topic"]
        started = time.monotonic()
        configured_max = inp.get("batch_size", self._config["polling"]["max_messages"])
        batch_size = self._state.effective_batch_size(topic, configured_max)
        try:
            batch = self._read_topic(inp, batch_size)
        except TransportError as exc:
            raise TemporaryFailure("transport", str(exc), topic=topic) from exc

        received_at = self._clock()
        self._state.set_dependency("transport", True)
        self._state.increment("read", len(batch))
        vis = inp.get("visibility_timeout_seconds", self._config["transport"]["visibility_timeout_seconds"])
        dest_timeout = self._config["destination"]["timeout_seconds"]

        for idx, msg in enumerate(batch):
            if idx and (time.monotonic() - started + dest_timeout) >= vis:
                remaining = [m["receipt"] for m in batch[idx:]]
                self._logger.log("warn", "batch approaching visibility deadline", topic=topic, returned=len(remaining))
                self._nack_delay(topic, remaining, 0.0, "visibility deadline approaching")
                break
            try:
                self._handle_message(inp, msg, received_at)
            except TemporaryFailure as failure:
                remaining = [m["receipt"] for m in batch[idx + 1 :]]
                failure.delay_seconds = self._state.enter_pause(topic=topic)
                lease = self._hold(inp, msg["receipt"], failure)
                if lease != LEASE_HELD:
                    lost = self._still_leased(msg["receipt"], lease)
                    self._nack_delay(topic, [*lost, *remaining], failure.delay_seconds, str(failure))
                    raise
                self._nack_delay(topic, remaining, failure.delay_seconds, str(failure))
                self._retry_held(inp, msg, received_at, failure)
                break
        if not batch:
            self._state.on_topic_recovered(topic)
        return bool(batch)

    def _read_topic(self, inp: dict[str, Any], batch_size: int) -> list[dict[str, Any]]:
        topic = inp["topic"]
        try:
            return self._transport.read(topic, batch_size)
        except SubscriptionMissingError:
            self._logger.log("warn", "recreating missing subscription", topic=topic)
            self._subscribe_input(inp)
            return self._transport.read(topic, batch_size)

    def _handle_message(self, inp: dict[str, Any], msg: dict[str, Any], received_at: datetime) -> None:
        topic = inp["topic"]
        receipt = msg["receipt"]
        raw_event = msg["event"]
        canonical: dict[str, Any] | None = None

        try:
            if not isinstance(raw_event, dict):
                self._dead_letter(topic, receipt, "invalid message body", None)
                return
            if inp.get("when") and not matches_specification(inp["when"], raw_event):
                self._ack(topic, receipt, raw_event)
                return
            canonical = self._builder.build_canonical(raw_event, msg["deliveries"], inp, received_at, self._clock())
            ticket = self._reserve_key(canonical, topic)
            if ticket and ticket.state is LeaseState.COMPLETED:
                self._state.increment("duplicates")
            elif ticket and ticket.state is LeaseState.IN_PROGRESS:
                self._nack_delay(topic, [receipt], float(ticket.retry_after_seconds), "key lease in progress")
                return
            else:
                self._deliver_and_publish(canonical, ticket, topic)
        except MappingError as exc:
            self._dead_letter(topic, receipt, str(exc), canonical)
            return
        except DestinationRejectedError:
            self._dead_letter(topic, receipt, "rejected by destination", canonical)
            return
        except PermanentTransportError:
            self._dead_letter(topic, receipt, "output rejected by transport", canonical)
            return
        except TemporaryFailure:
            raise
        except Exception as exc:
            self._dead_letter(topic, receipt, f"unexpected {type(exc).__name__}", canonical)
            return

        self._ack(topic, receipt, canonical)

    def _derive_idempotency_key(self, canonical: dict[str, Any]) -> str:
        idem_cfg = self._config.get("idempotency") or {}
        key_path = idem_cfg.get("key_path")
        if key_path:
            val = extract_path(key_path, canonical)
            if val is not MISSING and val is not None:
                return f"{self._subscription}:{val}"
        return f"{self._subscription}:{canonical['id']}"

    def _reserve_key(self, canonical: dict[str, Any], topic: str) -> LeaseTicket | None:
        if self._idempotency is None:
            return None
        key = self._derive_idempotency_key(canonical)
        try:
            ticket = self._idempotency.reserve(key)
        except IdempotencyRejectedError as exc:
            raise TemporaryFailure(KEY_REJECTED, str(exc), topic=topic) from exc
        except IdempotencyUnavailableError as exc:
            if self._config["idempotency"]["on_unavailable"] == "fail_closed":
                raise TemporaryFailure("idempotency", str(exc), topic=topic) from exc
            self._state.set_dependency("idempotency", False)
            self._logger.log("warn", "continuing without deduplication", canonical, detail=str(exc))
            canonical["dedupverified"] = False
            return None
        self._state.set_dependency("idempotency", True)
        return ticket

    def _deliver_and_publish(self, canonical: dict[str, Any], ticket: LeaseTicket | None, topic: str) -> None:
        key = self._derive_idempotency_key(canonical)
        try:
            try:
                response = self._destination.deliver(canonical)
            except DestinationUnavailableError as exc:
                raise TemporaryFailure("destination", str(exc), topic=topic) from exc
            self._state.increment("delivered")
            if response is not None:
                self._publish_output(canonical, response, topic)
        except Exception:
            if ticket and ticket.owner and self._idempotency is not None:
                try:
                    self._idempotency.release(key, ticket.owner)
                except IdempotencyError as exc:
                    self._logger.log("warn", "failed to release idempotency key", canonical, detail=str(exc))
            raise
        if ticket and ticket.owner and self._idempotency is not None:
            try:
                self._idempotency.complete(key, ticket.owner)
            except IdempotencyError as exc:
                self._logger.log("warn", "failed to complete idempotency key", canonical, detail=str(exc))

    def _publish_output(self, canonical: dict[str, Any], response: dict[str, Any], topic: str) -> None:
        output_cfg = self._config["output"]
        derived = self._builder.build_output(canonical, response, output_cfg["event_type"], self._clock())
        try:
            sub_count = self._transport.publish(output_cfg["topic"], derived)
        except TransportError as exc:
            raise TemporaryFailure("transport", str(exc), topic=topic) from exc
        if sub_count == 0:
            self._state.increment("no_subscriber")
            self._logger.log("warn", "publish without subscribers", canonical, topic=output_cfg["topic"])
            if output_cfg["on_no_subscriber"] == "reject":
                raise TemporaryFailure(NO_SUBSCRIBER, output_cfg["topic"], topic=topic)
        self._state.increment("published")

    def _ack(self, topic: str, receipt: str, event: dict[str, Any] | None) -> None:
        try:
            valid = self._transport.ack(topic, receipt)
        except TransportError as exc:
            raise TemporaryFailure("transport", str(exc), topic=topic) from exc
        if not valid:
            self._logger.log("warn", "expired receipt on ack", event, topic=topic)
            return
        self._state.increment("acked")
        self._state.on_topic_ack(topic)

    def _dead_letter(self, topic: str, receipt: str, reason: str, event: dict[str, Any] | None) -> None:
        self._logger.log("error", "permanent message rejection", event, topic=topic, reason=reason)
        try:
            self._transport.nack(topic, [receipt], reason, permanent=True)
        except TransportError as exc:
            raise TemporaryFailure("transport", str(exc), topic=topic) from exc
        self._state.increment("dead_lettered")
        self._state.on_topic_recovered(topic)

    def _nack_delay(self, topic: str, receipts: list[str], delay: float, reason: str) -> None:
        if not receipts:
            return
        try:
            self._transport.nack(topic, receipts, reason, delay_seconds=delay, permanent=False)
            self._state.increment("nacked", len(receipts))
        except TransportError as exc:
            self._logger.log("warn", "nack rejected by transport", detail=str(exc))

    def _health_probe(self, dependency: str):
        """The health check of a dependency that has one; None for the other causes of a pause."""
        if dependency == "destination":
            return self._destination.check_health
        if dependency == "idempotency" and self._idempotency is not None:
            return self._idempotency.check_health
        return None

    def _hold(self, inp: dict[str, Any], receipt: str, failure: TemporaryFailure) -> str:
        """Extends the lease over the pause and the probe; anything but held returns the message to the queue."""
        if self._health_probe(failure.dependency) is None:
            return LEASE_FAILED
        return self._extend(inp["topic"], receipt, failure.delay_seconds + self._retry_seconds(inp))

    def _extend(self, topic: str, receipt: str, seconds: float) -> str:
        """Asks the transport for the lease: held, expired when the receipt is refused, failed on any error."""
        try:
            held = receipt in self._transport.extend(topic, [receipt], seconds)
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            self._logger.log("warn", "lease extension rejected by transport", topic=topic, detail=detail)
            return LEASE_FAILED
        if not held:
            self._logger.log("warn", "lease not extended", topic=topic)
            return LEASE_EXPIRED
        return LEASE_HELD

    @staticmethod
    def _still_leased(receipt: str, lease: str) -> list[str]:
        """The receipt to nack after a lost hold; none when it expired, since the transport already returns it."""
        return [] if lease == LEASE_EXPIRED else [receipt]

    def _retry_seconds(self, inp: dict[str, Any]) -> float:
        """Lease of one retry: that of a fresh read, never below the calls of the retry plus a margin."""
        visibility = inp.get("visibility_timeout_seconds", self._config["transport"]["visibility_timeout_seconds"])
        calls = self._config["destination"]["timeout_seconds"]
        if self._idempotency is not None:
            calls += 2 * self._config["idempotency"]["timeout_seconds"]
        return max(visibility, calls + HOLD_MARGIN_SECONDS)

    def _hold_again(self, inp: dict[str, Any], receipt: str, failure: TemporaryFailure) -> None:
        """Starts the next pause with the lease extended over it; a lost hold returns the message and raises."""
        topic = inp["topic"]
        failure.delay_seconds = self._state.enter_pause(topic=topic)
        lease = self._hold(inp, receipt, failure)
        if lease != LEASE_HELD:
            self._nack_delay(topic, self._still_leased(receipt, lease), failure.delay_seconds, str(failure))
            raise failure

    def _retry_held(
        self, inp: dict[str, Any], msg: dict[str, Any], received_at: datetime, failure: TemporaryFailure
    ) -> None:
        """Retries the held message; every dependency that failed stays unavailable until the hold ends."""
        failed = {failure.dependency}
        try:
            ended = self._retry_until_the_hold_ends(inp, msg, received_at, failure, failed)
        except TemporaryFailure as lost:
            self._mark_available(failed - {lost.dependency})
            raise
        if ended:
            self._mark_available(failed)
            self._state.exit_pause()

    def _retry_until_the_hold_ends(
        self,
        inp: dict[str, Any],
        msg: dict[str, Any],
        received_at: datetime,
        failure: TemporaryFailure,
        failed: set[str],
    ) -> bool:
        """Pauses, probes, takes a fresh lease and calls again; False when stop was requested instead."""
        topic = inp["topic"]
        receipt = msg["receipt"]
        while True:
            self._wait_holding(inp, receipt, failure)
            if self._stopping:
                self._nack_delay(topic, [receipt], 0.0, "worker stopping")
                return False
            lease = self._extend(topic, receipt, self._retry_seconds(inp))
            if lease != LEASE_HELD:
                self._nack_delay(topic, self._still_leased(receipt, lease), 0.0, "lease lost before the retry")
                return True
            try:
                self._handle_message(inp, msg, received_at)
                return True
            except TemporaryFailure as again:
                self._hold_again(inp, receipt, again)
                failed.add(again.dependency)
                failure = again

    def _mark_available(self, dependencies: set[str]) -> None:
        for dependency in dependencies:
            self._state.set_dependency(dependency, True)

    def _wait_holding(self, inp: dict[str, Any], receipt: str, failure: TemporaryFailure) -> None:
        """Sleeps the pause and waits for the health probe; the dependency stays unavailable until the hold ends."""
        self._state.set_dependency(failure.dependency, False)
        self._logger.log(
            "warn", "worker paused holding the message", detail=str(failure), delay_seconds=failure.delay_seconds
        )
        self._sleep(failure.delay_seconds)
        probe = self._health_probe(failure.dependency)
        while not self._stopping and not probe():
            self._hold_again(inp, receipt, failure)
            self._sleep(failure.delay_seconds)

    def _pause(self, failure: TemporaryFailure) -> None:
        dep = failure.dependency
        if dep not in NON_DEPENDENCY_CAUSES:
            self._state.set_dependency(dep, False)
        delay = failure.delay_seconds
        if delay is None:
            delay = self._state.enter_pause(topic=failure.topic)
        level = "error" if isinstance(failure.__cause__, TransportConfigurationError) else "warn"
        self._logger.log(level, "worker paused", detail=str(failure), delay_seconds=delay)
        self._sleep(delay)
        probe = self._health_probe(dep)
        if probe is not None:
            while not self._stopping and not probe():
                self._sleep(self._state.enter_pause(topic=failure.topic))
            self._state.set_dependency(dep, True)
        self._state.exit_pause()
