# Changelog

## 2.0.0

- Migrated package, HTTP routes, contracts, logs, and errors to English.
- Refactored into standardized Hexagonal Architecture with Repository, Policy, and Composition Root patterns.
- Added full JSON configuration support via `contracts/config.schema.json`.
- Added pluggable `memory` and optional AWS `dynamodb` repository adapters.
- Added bilingual EN and PT-BR documentation following the Golden Path template.

### Hardening after the architecture audit

HTTP contract:

- The 409 answer for a key held by another caller is now an RFC 9457 problem document of type `key-in-progress`. `Retry-After` is unchanged; the lease is described by the extension members `key_status` and `expires_at`, because `status` is reserved for the HTTP status.
- New problem type `invalid-body` (422) for missing or unknown body fields. `malformed-body` is always 400. Each problem type has one HTTP status.
- Unsupported methods answer 405 with `Allow`; requests refused by the HTTP parser are problem documents too.
- The 503 detail is a fixed sentence; the cause goes only to the log.
- `contracts/openapi.json` is a complete OpenAPI 3.1 document, checked against the running server by a contract test.
- A duration too large for a float (a 400-digit integer) answers 422 `invalid-ttl` instead of dropping the connection.
- An unexpected defect answers 500 `internal-error` with a fixed detail, declared on every operation; the cause goes only to the log.

Configuration:

- Unknown keys are rejected at every level; booleans, overflowing numbers and non-ASCII digits are rejected; the loader and the schema give the same verdict.
- `key_policy.pattern` is checked for unsafe shapes and its default no longer carries a length, which belongs to `key_policy.max_length`.
- The pattern check walks the tree of the standard library parser and prices the match as starts times choices times length on the longest key, against a measured budget of `2000000`; a group entered and an iteration of a repeated body that is not a single character each add a step. It is a conservative check of trusted configuration, not a guarantee. Inline comments, the verbose flag, backreferences, conditional groups, lookahead, lookbehind, a variable quantifier on more than one character, a repetition of something that can match the empty string, groups nested deeper than 8 levels and patterns it cannot analyse are refused; the error message names the reason and the rewrite. A client reset in the middle of a request body is logged at `info` and no longer answered.
- `/health` reports `ready` false and `dependencies.storage` when the storage does not answer; a repeated `Content-Length` answers 400; the contract declares the 405 answer of every method; a client disconnect is logged at `info`.
- A locked SQLite file is given up after `storage.sqlite_timeout_seconds` in total; the wait used to be counted twice.
- The schema requires `storage.dynamodb_table_name` when the backend is `dynamodb` and `storage.dynamodb_endpoint_url` when `storage.local_emulator` is true, as the loader does; an explicit `null` table name is rejected.
- `observability.key_hash_algorithm` accepts `sha256`, `sha512` or `blake2b`.
- `storage.sqlite_filename` must be a bare file name.
- New `storage.local_emulator` flag. An endpoint alone no longer injects placeholder credentials.

Storage:

- SQLite: concurrent callers share one wait budget on a locked file; expired rows are purged periodically.
- DynamoDB: bounded retry when the competing item vanishes, owner, status and expiry guards on completion and release, and provider errors classified as unavailable or misconfigured.
- `boto3` is a plain lazy import declared in `block.json` under `optional_dependencies`.
