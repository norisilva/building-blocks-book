"""Distributor worker orchestrating projection rules, transport ports, and resilience state machine."""

from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any

from distributor.domain.errors import (
    NoSubscriberError,
    PermanentTransportError,
    ProjectionError,
    TransportConfigurationError,
    TransportError,
)
from distributor.domain.projection import project_event
from distributor.domain.resilience import ResilienceStateMachine
from distributor.ports.outbound import EventTransportPort, StructuredLogger

PERMANENT_ERRORS = (ProjectionError, PermanentTransportError)
TRANSIENT_ERRORS = (TransportError, NoSubscriberError)
MIN_IDLE_PAUSE_SECONDS = 0.1


class DistributorWorker:
    def __init__(
        self,
        config: dict[str, Any],
        transport: EventTransportPort,
        state: ResilienceStateMachine,
        logger: StructuredLogger,
        sleep_fn=None,
        monotonic=time.monotonic,
        clock=lambda: datetime.now(timezone.utc),
        hex_gen=secrets.token_hex,
    ) -> None:
        self._config = config
        self._transport = transport
        self._state = state
        self._logger = logger
        self._stop = threading.Event()
        self._sleep = sleep_fn or self._stop.wait
        self._monotonic = monotonic
        self._clock = clock
        self._hex_gen = hex_gen
        self._subscribed: set[str] = set()
        self._blocked_until: dict[str, float] = {}

    def stop(self) -> None:
        """Asks the loop to end; a pause in progress is interrupted at once."""
        self._stop.set()

    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                self._logger.log("error", "unexpected distributor failure", error_type=type(exc).__name__)
                delay = self._state.enter_pause()
                self._sleep(delay)
                self._state.exit_pause()

    def poll_once(self) -> None:
        """Polls every source that is not waiting out a backoff; a failing source never holds the others."""
        sources = [src["topic"] for src in self._config["sources"]]
        now = self._monotonic()
        due = [topic for topic in sources if self._blocked_until.get(topic, now) <= now]
        wait_per_source = self._config["polling"]["wait_seconds"] if len(sources) == 1 else 0.0
        busy = [self._poll_source(topic, wait_per_source) for topic in due]
        if not any(busy):
            self._idle(polled=len(due), long_polled=len(sources) == 1)

    def _poll_source(self, topic: str, wait_seconds: float) -> bool:
        """Returns True when the source had work or failed, so the caller must not idle."""
        self._blocked_until.pop(topic, None)
        self._state.exit_pause(topic)
        try:
            if topic not in self._subscribed:
                self._subscribe(topic)
            batch_size = self._state.effective_batch_size(topic, self._config["polling"]["max_messages"])
            batch = self._transport.read(topic, batch_size, wait_seconds)
        except TransportError as err:
            self._subscribed.discard(topic)
            self._block(topic, err, [])
            return True

        self._state.set_transport_ok(True, topic)
        if not batch:
            self._state.on_topic_healthy(topic)
            return False
        self._state.increment("read", len(batch))
        self._handle_batch(topic, batch)
        return True

    def _idle(self, polled: int, long_polled: bool) -> None:
        pending = [until - self._monotonic() for until in self._blocked_until.values()]
        wait = self._config["polling"]["wait_seconds"]
        if polled == 0:
            self._sleep(max(min(pending), 0.0))
        elif not long_polled or wait <= 0:
            # A zero wait means the read returned at once, so the loop still needs a bounded pause.
            self._sleep(max(min([max(wait, MIN_IDLE_PAUSE_SECONDS), *pending]), 0.0))

    def _subscribe(self, topic: str) -> None:
        tr = self._config["transport"]
        self._transport.subscribe(topic, tr["max_deliveries"], tr["visibility_timeout_seconds"])
        self._subscribed.add(topic)
        if len(self._subscribed) == len(self._config["sources"]):
            self._state.mark_ready()
        self._logger.log("info", "subscription ready", topic=topic)

    def _handle_batch(self, topic: str, batch: list[dict[str, Any]]) -> None:
        for idx, msg in enumerate(batch):
            try:
                self._handle_message(topic, msg["receipt"], msg["event"])
            except TRANSIENT_ERRORS as err:
                self._block(topic, err, [m["receipt"] for m in batch[idx:]])
                return

    def _handle_message(self, topic: str, receipt: str, event: dict[str, Any]) -> None:
        try:
            projections = project_event(topic, event, self._config, self._clock(), self._hex_gen)
            for target, dest_topic, derived in projections:
                self._publish_target(target, dest_topic, derived)
        except TRANSIENT_ERRORS:
            raise
        except Exception as err:
            reason = str(err) if isinstance(err, PERMANENT_ERRORS) else f"unexpected {type(err).__name__}"
            self._dead_letter(topic, receipt, event, reason)
            return

        if not self._transport.ack(topic, receipt):
            self._logger.log("warn", "expired receipt on ack", event, topic=topic)
            return
        self._state.increment("acked")
        if not projections:
            self._state.increment("no_target")
        self._state.on_topic_healthy(topic)

    def _dead_letter(self, topic: str, receipt: str, event: Any, reason: str) -> None:
        rejected = self._transport.nack(topic, [receipt], reason, permanent=True)
        self._state.increment("dead_lettered", rejected)
        self._state.on_topic_healthy(topic)
        self._logger.log("error", "permanent rejection", event, topic=topic, reason=reason)
        if not rejected:
            self._logger.log("warn", "expired receipt on permanent rejection", event, topic=topic)

    def _publish_target(self, target: dict[str, Any], dest_topic: str, derived: dict[str, Any]) -> None:
        subs = self._transport.publish(dest_topic, derived)
        if subs == 0:
            self._state.increment("no_subscriber")
            self._logger.log("warn", "publish without subscribers", derived, topic=dest_topic)
            if target["on_no_subscriber"] == "reject":
                raise NoSubscriberError(f"target {target['name']} has no subscribers")
        self._state.increment("published")

    def _block(self, topic: str, err: Exception, receipts: list[str]) -> None:
        """Registers one failure of the source, returns its unhandled messages and starts its backoff."""
        if isinstance(err, TransportError):
            self._state.set_transport_ok(False, topic)
        delay = self._state.enter_pause(topic)
        if receipts:
            self._nack_delay(topic, receipts, delay, str(err))
        self._blocked_until[topic] = self._monotonic() + delay
        if isinstance(err, TransportConfigurationError):
            self._logger.log("error", "transport configuration error", topic=topic, detail=str(err))
        self._logger.log("warn", "source paused", topic=topic, detail=str(err), delay_seconds=delay)

    def _nack_delay(self, topic: str, receipts: list[str], delay: float, reason: str) -> None:
        try:
            count = self._transport.nack(topic, receipts, reason, delay_seconds=delay, permanent=False)
            self._state.increment("nacked", count)
        except TransportError as err:
            self._state.set_transport_ok(False, topic)
            self._logger.log("warn", "nack failed", topic=topic, detail=str(err))
