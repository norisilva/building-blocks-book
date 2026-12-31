# Product Challenge

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

Build a new order-analysis product by writing only the business rule function `decide` in `challenge/skeleton/product/decision.py`. All ingestion, deduplication, fan-out projection, multi-channel communication, and discovery are handled by building blocks.

## Steps

1. Query the catalog using `python -m bb discover --query "deduplication"` in English or `python -m bb discover --query "duplicidade" --locale pt-BR` in Portuguese.
2. Read the business rules in [RULES.md](RULES.md).
3. Implement `decide` in `challenge/skeleton/product/decision.py`.
4. Run end-to-end verification

```bash
python challenge/acceptance --with-failures
```

Compare against the reference implementation

```bash
python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures
```

## What the Acceptance Checks

The harness derives every expected result from [RULES.md](RULES.md) and compares content, not counts. It checks the exact `(order_id, decision, reason)` of each analytics record, the exact reference and amount of each accounting entry, the exact `(order_id, channel, template)` of each dispatch, and the id of each message in the dead-letter queue.

Besides the files in `challenge/samples`, the harness publishes hidden boundary orders that it generates itself, with amounts placed on both sides of every limit in the rules and amounts far from the limits, up to ten times each one. A solution written to match the samples only does not pass.

Before the flow, the harness asks the product directly about the same amounts and about a few more drawn for that run, one inside each range between the limits for every channel. The seed of the draw is printed in the output, also when a drawn amount fails. To repeat a run, pass the seed with `--seed` or set `CHALLENGE_PROBE_SEED`. The rules define no negative amount, and the product refuses one as an invalid order, so the harness does not send any.

A correct solution prints these totals, which the harness computes from the published events

```text
ok - complete flow verified (39 in, 37 decided, 16 accounting, 37 analytics, 65 dispatches, 1 DLQ)
```

The 39 messages produce 37 decisions because one order is delivered twice and one message is invalid and ends in the dead-letter queue. With `--with-failures` the harness also stops the distributor, publishes everything, and requires the same results after the restart.

The command exits with 0 on success, 1 when the product gives a wrong result, and 2 on a usage error such as a missing path. Failures are reported in one line, without a traceback.

## Timing Assumptions

These values come from `challenge/skeleton/config` and from the harness. A solution that ignores them fails even when the rule is right.

- Ingestion waits `5` s for the product to answer each order. A slower answer counts as a failure and the message is delivered again.
- A message that was not confirmed returns to the queue after `30` s, and after `5` deliveries it goes to the dead-letter queue.
- The harness waits up to `20` s for the expected messages of each output topic.
- The product serves requests concurrently, one thread per request, so `decide` can run for several orders at the same time. Keep it a pure function, without shared mutable state, sleeps, or network calls.
- Delivery is at least once. The idempotency block ensures one decision per order, provided that `decide` returns the same answer for the same order.
