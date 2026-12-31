# Specification - Idempotency Block v2.0.0

Language - [English](SPEC.md) | [Português (BR)](SPEC.pt-BR.md)

## Functional Scope

- Reserve a key with lease and retention TTLs via `PUT /v1/keys/{key}`.
- Mark an active lease completed via `POST /v1/keys/{key}/completion`.
- Release an active lease via `DELETE /v1/keys/{key}?owner=...`.
- Query active key state via `GET /v1/keys/{key}`.
- Expose readiness, status, and counters via `GET /health`.

## HTTP Behavior

- Reserving a new or expired key answers 201 with the owner token, sent only once.
- Reserving a completed key answers 200 with the key record.
- Reserving a key that another caller holds answers 409 with `Retry-After` and a problem document of type `key-in-progress`, whose extension members `key_status` and `expires_at` describe the lease.
- Releasing a missing or expired key answers 204 and changes nothing.
- A method the route does not support answers 405 with the `Allow` header, and the contract declares that answer for every method. `HEAD` is not supported.
- `Content-Type` is not inspected: a body is always read as UTF-8 JSON.
- `GET /health` answers 200 with status `ok`, or 503 with status `unavailable` when the storage does not answer. The field `ready` is true only with status `ok`, and `dependencies.storage` repeats the status of the storage.

Every error is an RFC 9457 `application/problem+json` document, and each problem type has a single HTTP status.

| Problem type | Status | When |
| --- | --- | --- |
| `malformed-body` | 400 | The body is not UTF-8 JSON or is truncated, or `Content-Length` is missing, invalid or repeated |
| `invalid-key` | 400 | The key breaks the key policy |
| `not-found` | 404 | Unknown route, or key missing or expired |
| `method-not-allowed` | 405 | The route exists and does not accept the method |
| `key-in-progress` | 409 | Another caller holds the lease |
| `owner-mismatch` | 409 | The owner token is not the one of the lease |
| `already-completed` | 409 | The key was already completed |
| `payload-too-large` | 413 | The body exceeds `http.max_body_bytes` |
| `invalid-body` | 422 | The body is JSON but not an object, or has a missing or unknown field |
| `invalid-ttl` | 422 | A duration is not a number or is outside the TTL policy |
| `missing-owner` | 422 | The owner token is empty, or absent from the release query |
| `internal-error` | 500 | An unexpected defect; the cause goes only to the log |
| `storage-unavailable` | 503 | The storage does not answer or is misconfigured |

Requests refused by the HTTP parser before a route is known use the types `bad-request`, `request-timeout`, `uri-too-long`, `request-header-fields-too-large` and `http-version-not-supported`.

## Operational Limits

- The block does not give exactly-once execution. If the caller crashes after the side effect and before completing, the lease expires and the redelivery repeats the effect. Consumers keep the effect idempotent or accept that window.
- A lease is a time limit, not a lock on the work. A caller that outlives its lease can run at the same time as the next owner; the late completion is refused, the late effect is not undone.
- The `memory` backend loses every key on restart. The `sqlite` backend keeps keys across restarts, on one machine and one process per file. Only the `dynamodb` backend supports several instances.
- A lost SQLite file means every key is new again, so redelivered messages are processed as new.
- The counters of `/health` live in memory, start at zero on every restart and are not shared between instances.
- The server stops cleanly on SIGTERM, on Ctrl+C and, on Windows, on Ctrl+Break: it stops accepting connections, closes the listening socket and exits with code 0. A request being answered at that moment is not drained and the caller sees a broken connection; a reservation it had just taken expires with its lease.
- Expired keys are removed when touched and by a purge that runs at most once per minute during reservations. There is no background thread, so an idle instance keeps expired rows on disk. In DynamoDB the native TTL removes them with the delay of the service.
- Expiry uses the clock of the instance. With several instances, clock difference between them widens or narrows a lease by that difference.
- A locked SQLite file answers 503 after `storage.sqlite_timeout_seconds`: the wait for the lock inside the process and the wait for the file share a single deadline, counted once for concurrent callers.
- There is no authentication or TLS in the block. Whoever reaches the port can reserve and read keys, and the owner token only separates callers from one another.
- Configuration is trusted input. The key pattern check is a conservative static cost budget for a pattern written by the operator, not a guarantee against every pattern: it reads the pattern as the standard library parses it, prices the match on a key of `key_policy.max_length` characters as starts times choices times length, where a group entered and an iteration of a repeated body that is not a single character each count as one more step of the length, and refuses a cost above `2000000`. It refuses outright a pattern longer than 256 characters, an inline comment, the verbose flag, a backreference, a conditional group, lookahead and lookbehind, a variable quantifier on anything other than a single character or character class, a repetition with a count above 1 of something that can match the empty string, groups nested deeper than 8 levels, and what it cannot analyse; without the parser of the standard library (`re._parser`) it refuses every pattern. It also refuses harmless patterns: `^[a-z]+-[a-z]+-[0-9]+$` becomes `^[a-z]{1,20}-[a-z]{1,20}-[0-9]{1,12}$`, `^\w+@\w+\.\w+$` becomes `^\w{1,24}@\w{1,24}\.\w{2,12}$` and `^[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*$` becomes `^[A-Za-z0-9._:-]+$`. The slowest accepted pattern found took 0.03 s on a key of 1024 characters on the development machine; that is the worst case found by directed search and fuzzing, not a proven maximum.
- A client that disconnects is logged at level `info`, not `error`.

## Architectural Constraints

- Strict Hexagonal Architecture `domain/`, `ports/`, `application/`, `adapters/`, `config/`, `bootstrap.py`.
- Pluggable `KeyRepository` supporting `sqlite`, `memory`, and optional `dynamodb`.
- Customizable `KeyPolicy` and `TtlPolicy` validated against `contracts/config.schema.json`.
- Standard library only. `boto3` is imported inside the `dynamodb` adapter and declared in `block.json` as an optional dependency.
