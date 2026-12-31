# Challenge Events Contract

Language - [English](events-contract.md) | [Português (BR)](../pt-br/events-contract.md)

Defines the canonical `data` payloads owned by the challenge product. Building blocks never hardcode these business fields and reference them strictly through declarative paths.

## 1. `example.analysis.requested.v1`

Formal schema - [example.analysis.requested.v1.schema.json](events/example.analysis.requested.v1.schema.json).

| Field | Type | Meaning |
| --- | --- | --- |
| `order_id` | string | Source order identifier mapped into CloudEvents `subject` |
| `amount_cents` | integer >= 0 | Order amount in minor currency units |
| `origin_channel` | string | Input topic origin such as `channel-a`, `channel-b`, or `channel-c` |
| `contact.email` | string or null | Applicant email address |
| `contact.phone` | string or null | Applicant phone number |
| `contact.device_id` | string or null, optional | Device identifier used by push channels |

## 2. `example.analysis.decided.v1`

Formal schema - [example.analysis.decided.v1.schema.json](events/example.analysis.decided.v1.schema.json).

Carries all fields from `example.analysis.requested.v1` plus

- `decision` - `approved` or `rejected`
- `reason` - 1 to 200 characters explaining the rule outcome without personal data

## 3. Downstream Derived Events

- `example.accounting.entry.requested.v1` - Published by `distributor` to `accounting.entries` only when `$.decision == "approved"`. Formal schema - [example.accounting.entry.requested.v1.schema.json](events/example.accounting.entry.requested.v1.schema.json).
- `example.analysis.recorded.v1` - Published by `distributor` to `analytics.events` for every decision with PII stripped. `reason` is `null` when the decided event carries none, because the mapping declares `"$default": null`. Formal schema - [example.analysis.recorded.v1.schema.json](events/example.analysis.recorded.v1.schema.json).
- `example.communication.requested.v1` - Published by `communication` to `communications.dispatches` once per matched channel with present recipient. `subject` exists only for channels with format `subject_and_body` and `metadata` only when the channel declares it. Formal schema - [example.communication.requested.v1.schema.json](events/example.communication.requested.v1.schema.json).

## 4. CloudEvents Extensions

The schemas above describe only `data`. The blocks add these extension attributes to the envelope, all lowercase as CloudEvents 1.0 requires.

| Extension | Type | Set by | Meaning |
| --- | --- | --- | --- |
| `correlationid` | string | every block | Copied from the source event or derived deterministically from its `source` and `id` |
| `traceparent` | string | every block | W3C Trace Context value continued from the source event |
| `sourcetopic` | string | every block | Topic the source event was read from |
| `sourceid` | string | every block | `id` of the source event |
| `receivedat` | string, RFC 3339 | `ingestion` | Instant the block read the source event |
| `deliveries` | integer | `ingestion` | Delivery attempt of the source event at that read |
| `dedupverified` | boolean, optional | `ingestion` | `false` when the idempotency check could not be confirmed, absent otherwise; downstream blocks copy it |
