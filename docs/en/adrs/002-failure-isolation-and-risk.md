# ADR-002 Failure Isolation and Risk

Language - [English](002-failure-isolation-and-risk.md) | [Português (BR)](../../pt-br/adrs/002-failure-isolation-and-risk.md)

## Status

Accepted

## Context

Shared runtime capabilities concentrate operational blast radius. Consumers need explicit guarantees about how every block fails and how to protect their domain flows.

## Decision

- Every block declares `failure_modes` in `block.json` and in its documentation, stating modes, isolation boundaries, and required consumer behavior.
- Every process exposes `GET /health` with structured status `ok`, `degraded`, or `unavailable`, readiness flag, dependency states, and counters.
- Event-driven blocks implement an explicit resilience state machine covering `STARTING`, `READY`, `PAUSED`, and `RECOVERING_SINGLE` to prevent poison messages or dependency outages from exhausting retries of healthy batches.
- HTTP errors follow RFC 9457 `application/problem+json` with deterministic URN error types.

## Consequences

- Operational failure behavior is testable, predictable, and visible to humans and AI agents through the catalog.
