# Local Transport

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

Development tool that implements the v2 HTTP Event Transport Contract over SQLite, using the Python standard library only. It stands in for a managed broker on a developer machine. It is not meant for production.

## Quick Start

```bash
cd tools/local-transport
python -m local_transport
```

The process logs one JSON line with `listening` and the bound port. It exits with code `2` when the configuration or the storage is invalid and with code `3` when the port is busy. `Ctrl+C`, `SIGTERM` and, on Windows, `Ctrl+Break` (`SIGBREAK`) stop it the same way: the serving loop ends, the listening socket and the storage are closed and the exit code is `0`. On Windows a forced termination does not deliver `SIGTERM`, so nothing is lost but nothing is closed either.

## Environment Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `TRANSPORT_HOST` | `127.0.0.1` | Address to bind. |
| `TRANSPORT_PORT` | `8090` | Port to bind, `0` to `65535`, written in plain ASCII digits; `0` asks the system for a free port. Anything else logs one error line and exits with code `2`. |
| `TRANSPORT_DATA` | `local-data` | Folder that holds `transport.sqlite`. |

## Routes

| Route | Purpose |
| --- | --- |
| `GET /health` | Readiness, storage state and counters. |
| `GET /v1/topics` | Topics, subscriptions and their pending, in-flight and dead counts. |
| `POST /v1/topics/{topic}/messages` | Publish one CloudEvents 1.0 envelope. |
| `PUT /v1/topics/{topic}/subscriptions/{subscription}` | Create or update a subscription. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/reads` | Read messages, with optional long polling. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/acks` | Confirm messages by receipt. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/nacks` | Return messages, or reject them for good with `permanent`. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/extensions` | Extend the lease of messages still being handled, without spending a delivery. |
| `GET /v1/topics/{topic}/subscriptions/{subscription}/dlq` | List dead-lettered messages. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/dlq/{position}/requeue` | Put a dead-lettered message back in the queue. |

A known route called with another method answers 405 with the `Allow` header. An unknown route answers 404 for any method.

## Limits and Validation

- A request body may have at most 262144 bytes (256 KiB), counted in bytes of the UTF-8 text and not in characters. One byte more answers 413. The answer comes from the `Content-Length` header alone, without waiting for the body, and the connection is closed.
- The whole body must arrive within 10 s. A body that arrives in drops and misses that deadline answers 400 and the connection is closed.
- A published event must carry `specversion`, `id`, `source` and `type`. Every attribute name other than `data` and `data_base64` must match `[a-z0-9]{1,20}`. `time` and `receivedat` must be RFC 3339 timestamps, `deliveries` an integer from 1 up, and `dedupverified` a boolean. `data` and `data_base64` cannot come together, and `data_base64` must be valid base64. Each of these answers 400.
- A subscription accepts only `max_deliveries` (1 to 100, default 5) and `visibility_timeout_seconds` (0.1 to 3600, default 30). Any other field answers 422.
- A read accepts `max` (1 to 100, default 10) and `wait_seconds` (0 to 20, default 0).
- An extension requires `receipts`, a list of strings, and `visibility_timeout_seconds`, a number above 0 and up to 3600. A missing field, a wrong type or a value out of range answers 422.
- An empty body on subscription and read means the defaults. Any JSON value that is not an object, `null` included, answers 400.

## Errors

Errors are RFC 9457 documents served as `application/problem+json`. The `type` is `urn:tool:local-transport:error:` followed by the code, and each code has a single HTTP status, except `invalid-request`, whose status comes from the HTTP layer.

| Code | Status | When |
| --- | --- | --- |
| `invalid-request` | 400, 414, 431 or 505 | Request line or header block that the HTTP layer refuses. |
| `malformed-body` | 400 | Missing, incomplete, non-JSON or non-object body. |
| `invalid-event` | 400 | Envelope that breaks the CloudEvents rules above. |
| `invalid-name` | 400 | Topic or subscription name outside the accepted format. |
| `not-found` | 404 | Unknown route, subscription or dead-letter position. |
| `method-not-allowed` | 405 | Known route called with another method. |
| `payload-too-large` | 413 | Body above 262144 bytes. |
| `invalid-parameter` | 422 | Field with a wrong type, a value out of range or an unknown field. |
| `internal-error` | 500 | Unexpected failure. |
| `storage-unavailable` | 503 | The SQLite file stayed locked or unreadable. |

## Storage and Health

- All state lives in the SQLite file, so pending, in-flight and dead messages survive a restart. The counters in `/health`, `published` included, are computed from storage.
- Each call waits at most 2 s for the storage, adding the internal queue and a lock held by another program. Concurrent callers do not add up their waits.
- While the storage is locked, `/health` answers 503 with a health-shaped JSON body: `status` is `unavailable`, `ready` is `false` and `dependencies.storage` is `unavailable`. It returns to 200 with `dependencies.storage` equal to `ok` once the lock is released.
- A receipt that has expired, or that belongs to another subscription, is not confirmed. The answer lists it under `unknown`, apart from the confirmed ones in `acked`, and its message stays in the queue. A receipt repeated in one call counts once.

## Lease Extension

A consumer that needs more time than the lease gives calls the `extensions` route with the receipts it still holds. The lease of each one then expires `visibility_timeout_seconds` from the moment of the call, whatever time was left before, so the same route also shortens a lease. The delivery count does not change and the receipt stays valid: it can still be confirmed, returned or extended again.

The answer lists the receipts whose lease moved under `extended`. A receipt that is unknown, already expired, already confirmed, dead-lettered or from another subscription goes under `expired`, and nothing changes for it: an expired lease is not revived, and its message is delivered again with one more delivery. A receipt repeated in one call counts once.

## Contract

See [contracts/openapi.json](contracts/openapi.json), an OpenAPI 3.1 document. The suite in `tests/` drives the real server and fails when an answer is not declared there.
