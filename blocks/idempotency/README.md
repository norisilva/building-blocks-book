# Idempotency Building Block

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Purpose and Boundary

Tracks processed keys through explicit leases and completed retention periods so at-least-once deliveries do not produce duplicate side effects. Does not execute business logic or call other building blocks.

## Golden Path in 60 Seconds

```bash
cd blocks/idempotency
python -m idempotency
```

Reserve, inspect, and complete a key with safe default policies using SQLite storage.

```bash
curl -X PUT http://127.0.0.1:8120/v1/keys/order-001 -H "Content-Type: application/json" -d "{}"
```

## Customization Levels

| Level | Focus | Configuration Examples |
| --- | --- | --- |
| Basic | Golden Path defaults | Zero config file required, SQLite backend, 60s lease, 24h retention |
| Intermediate | Policy and limits | `key_policy.pattern`, `key_policy.namespace_prefix`, `ttl_policy.default_lease_seconds`, `http.max_body_bytes` |
| Advanced | Cloud backend and IaC | `storage.backend` set to `dynamodb` with [terraform/main.tf](terraform/main.tf) and `profile = "production"` |

## Configuration Reference

The file is JSON, validated against [contracts/config.schema.json](contracts/config.schema.json). Unknown keys are rejected at every level, and a boolean is never accepted where a number is expected.

| Field | Default | Meaning |
| --- | --- | --- |
| `storage.backend` | `sqlite` | One of `sqlite`, `memory`, `dynamodb` |
| `storage.sqlite_filename` | `keys.sqlite` | Bare file name inside the data directory; path separators are rejected |
| `storage.sqlite_timeout_seconds` | `1.0` | Total wait for a locked file, a single deadline shared by concurrent callers |
| `storage.dynamodb_table_name` | none | Required when the backend is `dynamodb` |
| `storage.dynamodb_region` | `us-east-1` | Region of the table |
| `storage.dynamodb_endpoint_url` | none | Alternative endpoint, for example a local emulator |
| `storage.dynamodb_hash_key_name` | `key` | Partition key attribute; must differ from the TTL attribute |
| `storage.dynamodb_ttl_attribute_name` | `expires_at` | Attribute used by the native table TTL |
| `storage.local_emulator` | `false` | Sends placeholder credentials to an emulator; requires an endpoint and must stay off in production |
| `key_policy.pattern` | `^[A-Za-z0-9._:-]+$` | Regular expression every key must match |
| `key_policy.max_length` | `200` | Maximum key length, up to 1024; the pattern does not need to carry a length |
| `key_policy.namespace_prefix` | empty | Prefix added to every stored key |
| `ttl_policy.default_lease_seconds` | `60` | Lease used when the caller sends none |
| `ttl_policy.min_lease_seconds` | `0.1` | Shortest lease a caller may request |
| `ttl_policy.max_lease_seconds` | `3600` | Longest lease a caller may request |
| `ttl_policy.default_retention_seconds` | `86400` | Retention of a completed key when the caller sends none |
| `ttl_policy.min_retention_seconds` | `1` | Shortest retention a caller may request |
| `ttl_policy.max_retention_seconds` | `2592000` | Longest retention a caller may request |
| `http.host` | `127.0.0.1` | Listening address |
| `http.port` | `8120` | Listening port; `0` picks a free one |
| `http.max_body_bytes` | `4096` | Request body limit, counted in bytes |
| `http.request_timeout_seconds` | `30` | Socket timeout of one request |
| `observability.key_hash_algorithm` | `sha256` | One of `sha256`, `sha512`, `blake2b`; keys appear in logs only as a digest |

The key pattern is checked before the process starts. Configuration is trusted input: the check is a conservative static cost budget for a pattern written by the operator, and it is not a guarantee against every pattern. It reads the pattern as the standard library parses it, never the text, and prices the match on a key of `key_policy.max_length` characters as starts times choices times length. Starts is 1, because a key is matched whole. Choices multiplies the lengths every variable quantifier may take and the alternatives of every alternation. Length is the number of steps the pattern walks with repetitions expanded: one per character, one more per group entered and one more per iteration of a repeated body that is not a single character. A cost above `2000000` is refused. The slowest accepted pattern found on the development machine took 0.03 s on a key of 1024 characters; that is the worst case found by directed search and fuzzing, not a proven maximum.

Refused outright, whatever the cost: a pattern longer than 256 characters, an inline comment (the characters `(?#` anywhere in the pattern), the verbose flag, a backreference, a conditional group, lookahead and lookbehind, a variable quantifier (`*`, `+`, `?`, `{m,n}`, `{n,}`) on anything other than a single character or character class, a repetition with a count above 1 of something that can match the empty string (such as `(?:\b){3}` or `(?:a?){2}`), groups nested deeper than 8 levels, and a pattern the check cannot analyse. The check needs the parser of the standard library (`re._parser`, Python 3.11 or newer); without it every pattern is refused. A group or an alternation may carry an exact count, such as `(?:ab){3}`.

The budget also refuses ordinary, harmless patterns, and the error message names the reason and the rewrite. Each variable segment multiplies the cost, so a key with several segments needs short bounded quantifiers. The last rewrite below is looser than the original, because it no longer forbids a doubled separator.

| Refused with the default `max_length` | Accepted rewrite |
| :--- | :--- |
| `^[a-z]+-[a-z]+-[0-9]+$` | `^[a-z]{1,20}-[a-z]{1,20}-[0-9]{1,12}$` |
| `^\w+@\w+\.\w+$` | `^\w{1,24}@\w{1,24}\.\w{2,12}$` |
| `^[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*$` | `^[A-Za-z0-9._:-]+$` |

Environment variables override the file and are validated by the same rules.

| Variable | Overrides |
| --- | --- |
| `IDEMPOTENCY_CONFIG` | Path of the configuration file, when `--config` is not given |
| `IDEMPOTENCY_HOST` | `http.host` |
| `IDEMPOTENCY_PORT` | `http.port` |
| `IDEMPOTENCY_DATA` | Data directory of the SQLite file, `local-data` by default |
| `IDEMPOTENCY_STORAGE_BACKEND` | `storage.backend` |
| `IDEMPOTENCY_DYNAMODB_TABLE` | `storage.dynamodb_table_name` |
| `AWS_REGION` | `storage.dynamodb_region` |
| `AWS_ENDPOINT_URL` | `storage.dynamodb_endpoint_url` |

The block runs on the standard library alone. The `dynamodb` backend is the only part that needs a third-party package, `boto3`, declared as an optional dependency in `block.json` and imported only when that backend is selected.

## When to Use and When to Exit the Golden Path

- Use when duplicate deliveries can cause duplicate charges, ledger entries, or external dispatches.
- Exit or skip when the downstream operation is already naturally idempotent.

## Contracts

- OpenAPI API contract - [contracts/openapi.json](contracts/openapi.json)
- Configuration JSON Schema - [contracts/config.schema.json](contracts/config.schema.json)

Every error is an RFC 9457 `application/problem+json` document. The list of problem types is in [SPEC.md](SPEC.md).

## Failure Modes and Recovery

One instance serves several consumers on the path of every message, so an outage reaches all of them at once. The block calls no other block, and the failure stops at its callers.

| Failure | What the block does | What the consumer does |
| --- | --- | --- |
| Process down | Nothing answers; stored keys are valid again when it returns | Decides beforehand, in its own configuration, between stopping until the block returns and continuing without the check |
| Storage unavailable | Answers 503 on every operation and on `/health`; recovers alone when storage returns | Same as process down |
| SQLite file locked by another process | Waits up to `storage.sqlite_timeout_seconds` in total and answers 503 | Uses a call timeout above that wait and treats 503 as process down |
| SQLite file lost | Does not recreate it while running; after a restart it starts empty and every key is new again | Keeps the side effect idempotent or accepts the repetition |
| Storage misconfigured | Answers 503 and logs `reason=storage-configuration` with the cause; the cause is not sent to the caller | The operator fixes table name, permissions or credentials |
| Caller reserves and crashes | The lease expires and the key is new again | Nothing; the redelivery finds the key free |
| The 201 answer is lost | The key stays in progress and the owner token is not sent again; reserving answers 409 with `Retry-After` | Waits and reserves again; a shorter lease shortens the wait |
| Caller completes or releases after the lease expired | Answers 409 if another caller reserved, 404 if nobody did; the other reservation is untouched | Uses a lease longer than its processing time and treats these answers as a warning |
| Caller crashes after the side effect and before `/completion` | The lease expires and the redelivery repeats the effect | Keeps the side effect idempotent or accepts the window |

Stopping protects against the duplicate effect and costs availability; continuing does the opposite. The block does not choose for the consumer, because the answer depends on the effect.

## Production Readiness Checklist

- Use the `dynamodb` backend with Terraform `profile = "production"` for KMS encryption, PITR, and deletion protection.
- Keep `storage.local_emulator` off; credentials come from the standard provider chain.
- Place behind platform authentication and TLS termination when binding outside `127.0.0.1`.
- Monitor `/health` counters and DynamoDB throttle alarms.
