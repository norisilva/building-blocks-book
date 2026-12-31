"""Communication worker orchestrating dynamic channels, template rules, and resilience."""

from __future__ import annotations

import secrets
import threading
from datetime import datetime, timezone
from typing import Any

from communication.domain.errors import (
    DispatchTooLargeError,
    NoSubscriberError,
    PermanentTransportError,
    TemplateRenderError,
    TransportConfigurationError,
    TransportError,
)
from communication.domain.resilience import ResilienceStateMachine
from communication.domain.templating import MessageTemplate, build_dispatches, ensure_publishable, select_rules
from communication.ports.outbound import EventTransportPort, StructuredLogger

CONTENT_ERRORS = (TemplateRenderError, DispatchTooLargeError, PermanentTransportError)
DELIVERY_ERRORS = (TransportError, NoSubscriberError)
MIN_EMPTY_POLL_SECONDS = 0.2


class CommunicationWorker:
    def __init__(
        self,
        config: dict[str, Any],
        templates: dict[str, MessageTemplate],
        transport: EventTransportPort,
        state: ResilienceStateMachine,
        logger: StructuredLogger,
        sleep_fn=None,
        clock=lambda: datetime.now(timezone.utc),
        hex_gen=secrets.token_hex,
    ) -> None:
        self._config = config
        self._templates = templates
        self._transport = transport
        self._state = state
        self._logger = logger
        self._stopped = threading.Event()
        self._sleep = sleep_fn or self._stopped.wait
        self._clock = clock
        self._hex_gen = hex_gen
        self._subscribed = False

    def stop(self) -> None:
        """Ask the loop to end: wakes a pause in progress; the batch in hand is finished first."""
        self._stopped.set()

    def run_forever(self) -> None:
        while not self._stopped.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                self._logger.log("error", "unexpected communication failure", error_type=type(exc).__name__)
                self._pause(mark_single=False)

    def poll_once(self) -> None:
        topic = self._config["source"]["topic"]
        try:
            batch = self._read_batch(topic)
        except TransportError as err:
            self._subscribed = False
            self._state.set_transport_ok(False)
            delay = self._pause(mark_single=False)
            self._log_pause(err, topic, delay)
            return

        self._state.set_transport_ok(True)
        if not batch:
            self._state.clear_recovery()
            self._pace_empty_poll()
            return
        self._state.increment("read", len(batch))
        self._process_batch(topic, batch)

    def _read_batch(self, topic: str) -> list[dict[str, Any]]:
        if not self._subscribed:
            tr = self._config["transport"]
            self._transport.subscribe(topic, tr["max_deliveries"], tr["visibility_timeout_seconds"])
            self._subscribed = True
            self._state.mark_ready()
        polling = self._config["polling"]
        batch_size = self._state.effective_batch_size(polling["max_messages"])
        return self._transport.read(topic, batch_size, polling["wait_seconds"])

    def _pace_empty_poll(self) -> None:
        """Without long polling an empty read returns at once: wait so the loop does not spin."""
        shortfall = MIN_EMPTY_POLL_SECONDS - self._config["polling"]["wait_seconds"]
        if shortfall > 0:
            self._sleep(shortfall)

    def _process_batch(self, topic: str, batch: list[dict[str, Any]]) -> None:
        for idx, msg in enumerate(batch):
            try:
                self._process_message(topic, msg)
            except DELIVERY_ERRORS as err:
                if isinstance(err, TransportError):
                    self._state.set_transport_ok(False)
                delay = self._state.enter_pause(mark_single=True)
                self._nack_delay(topic, [m["receipt"] for m in batch[idx:]], delay, str(err))
                self._log_pause(err, topic, delay, msg["event"])
                self._sleep(delay)
                self._state.exit_pause()
                return

    def _process_message(self, topic: str, msg: dict[str, Any]) -> None:
        """Handle one message. Only delivery errors escape: they stop the batch."""
        receipt, event = msg["receipt"], msg["event"]
        try:
            self._dispatch(event)
        except DELIVERY_ERRORS:
            raise
        except CONTENT_ERRORS as err:
            self._reject(topic, receipt, event, "permanent content rejection", str(err))
            return
        except Exception as exc:
            self._reject(topic, receipt, event, "unexpected failure on message", type(exc).__name__)
            return
        self._acknowledge(topic, receipt, event)

    def _dispatch(self, event: Any) -> None:
        dispatches = self._render(event)
        ensure_publishable(dispatches)
        for dispatch in dispatches:
            self._publish_dispatch(dispatch)

    def _render(self, event: Any) -> list[dict[str, Any]]:
        if not isinstance(event, dict):
            raise TemplateRenderError("event is not an object")
        if not isinstance(event.get("data"), dict):
            raise TemplateRenderError("event missing object data")
        rules = select_rules(self._config["rules"], event, self._config["match_strategy"])
        if not rules:
            self._state.increment("no_rule")
            return []
        dispatches = build_dispatches(self._config, self._templates, rules, event, self._clock(), self._hex_gen)
        if not dispatches:
            self._state.increment("no_recipient")
        return dispatches

    def _publish_dispatch(self, dispatch: dict[str, Any]) -> None:
        out_cfg = self._config["output"]
        subs = self._transport.publish(out_cfg["topic"], dispatch)
        if subs == 0:
            self._state.increment("no_subscriber")
            self._logger.log("warn", "publish without subscribers", dispatch, topic=out_cfg["topic"])
            if out_cfg["on_no_subscriber"] == "reject":
                raise NoSubscriberError("output topic has no subscribers")
        self._state.increment("published")

    def _reject(self, topic: str, receipt: str, event: Any, log_message: str, reason: str) -> None:
        nacked = self._transport.nack(topic, [receipt], reason, permanent=True)
        self._state.increment("dead_lettered", nacked)
        self._state.clear_recovery()
        self._logger.log("error", log_message, _loggable(event), topic=topic, reason=reason)

    def _acknowledge(self, topic: str, receipt: str, event: dict[str, Any]) -> None:
        if not self._transport.ack(topic, receipt):
            self._logger.log("warn", "expired receipt on ack", event, topic=topic)
            return
        self._state.increment("acked")
        self._state.clear_recovery()

    def _pause(self, mark_single: bool) -> float:
        delay = self._state.enter_pause(mark_single=mark_single)
        self._sleep(delay)
        self._state.exit_pause()
        return delay

    def _log_pause(self, err: Exception, topic: str, delay: float, event: Any = None) -> None:
        misconfigured = isinstance(err, TransportConfigurationError)
        self._logger.log(
            "error" if misconfigured else "warn",
            "transport misconfigured, worker paused" if misconfigured else "worker paused",
            _loggable(event),
            topic=topic,
            detail=str(err),
            delay_seconds=delay,
        )

    def _nack_delay(self, topic: str, receipts: list[str], delay: float, reason: str) -> None:
        try:
            count = self._transport.nack(topic, receipts, reason, delay_seconds=delay, permanent=False)
            self._state.increment("nacked", count)
        except TransportError as err:
            self._state.set_transport_ok(False)
            self._logger.log("warn", "nack failed", topic=topic, detail=str(err))


def _loggable(event: Any) -> dict[str, Any] | None:
    return event if isinstance(event, dict) else None
