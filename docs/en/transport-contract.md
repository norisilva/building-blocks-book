# Event Transport Contract v2.0.0

Language - [English](transport-contract.md) | [Português (BR)](../pt-br/transport-contract.md)

This contract defines how event-driven building blocks exchange CloudEvents 1.0 messages without coupling to a specific message broker. Local development runs against `tools/local-transport` while cloud mode plugs into `AwsSqsSnsTransport`.

Formal OpenAPI specification - [tools/local-transport/contracts/openapi.json](../../tools/local-transport/contracts/openapi.json).

## Core Semantics

- **Topic** - Named stream matching `^[a-z0-9][a-z0-9.-]{0,62}$`. Created lazily on first publish or subscription.
- **Message** - CloudEvents 1.0 JSON envelope up to 256 KiB containing required attributes `specversion`, `id`, `source`, and `type`.
- **Subscription** - Named consumer group per topic. Each subscription receives a copy of events published after its creation.
- **Delivery Guarantee** - At-least-once delivery with visibility lease and dead-letter routing when `max_deliveries` is exhausted.

## HTTP Operations

| Operation | Route | Success Status |
| --- | --- | --- |
| Publish event | `POST /v1/topics/{topic}/messages` | 202 |
| Create or update subscription | `PUT /v1/topics/{topic}/subscriptions/{subscription}` | 201 or 200 |
| Poll batch with lease | `POST /v1/topics/{topic}/subscriptions/{subscription}/reads` | 200 |
| Acknowledge receipts | `POST /v1/topics/{topic}/subscriptions/{subscription}/acks` | 200 |
| Reject with delay or permanently to DLQ | `POST /v1/topics/{topic}/subscriptions/{subscription}/nacks` | 200 |
| Extend the lease of receipts without counting a delivery | `POST /v1/topics/{topic}/subscriptions/{subscription}/extensions` | 200 |
| List dead letters | `GET /v1/topics/{topic}/subscriptions/{subscription}/dlq` | 200 |
| Requeue dead letter | `POST /v1/topics/{topic}/subscriptions/{subscription}/dlq/{position}/requeue` | 204 |
| Diagnostics and health | `GET /v1/topics` and `GET /health` | 200 |

## Readiness and Zero-Subscriber Protection

1. Consumers create their subscriptions before reporting `ready = true` on `/health`.
2. Orchestrators start consumers before producers for each topic.
3. Publishers inspect the returned `subscriptions` count and either reject temporarily or continue according to `on_no_subscriber`.

## Errors

Every error answer is an RFC 9457 problem document with media type `application/problem+json` and a stable URN in `type`. Each `type` maps to one HTTP status.

| Status | When |
| --- | --- |
| 400 | Malformed JSON, invalid CloudEvents envelope, invalid topic or subscription name, request body not received within the total deadline |
| 404 | Unknown route, topic, subscription or dead-letter position |
| 405 | Method not supported by the route; the answer carries `Allow` |
| 413 | Message larger than 262144 bytes, counted on the UTF-8 encoded body |
| 503 | Storage unavailable; the client may retry |

An expired or unknown receipt in `acks`, `nacks` or `extensions` is not an error. The answer is 200: `acks` and `nacks` report how many receipts were applied, and `extensions` lists under `expired` the receipts that are no longer leased.
