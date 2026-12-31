# Challenge Design

Language - [English](challenge-design.md) | [Português (BR)](../pt-br/challenge-design.md)

The challenge demonstrates the book thesis empirically. A new product ingests orders from three heterogeneous topics, enforces deduplication, applies order-limit decision rules, notifies accounting and analytics with stripped projections, and dispatches multi-channel user notifications.

## Sample Dataset Accounting

The 17 sample events in `challenge/samples/` exercise every boundary and failure path

- `orders.channel-a` - 5 events including 1 exact duplicate filtered by `idempotency`.
- `orders.channel-b` - 6 events including 1 malformed event missing required `total_cents`, routed permanently to DLQ by `ingestion`.
- `orders.channel-c` - 6 events exercising the stricter 50000 cents channel limit and rule precedence.

Expected outputs across downstream topics

- 15 unique decisions in `analyses.decided` and `analytics.events`
- 7 approved entries in `accounting.entries`
- 21 channel dispatches in `communications.dispatches`
- 1 dead-letter event in `orders.channel-b`

## Failure Isolation Proof

Running `python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures` stops `distributor` before publishing samples, proves `communication` still delivers all 21 dispatches while `accounting.entries` holds 0, restarts `distributor`, and verifies full catch-up of all 7 accounting and 15 analytics events.
