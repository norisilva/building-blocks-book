# Specification - __TITLE__ Block

## Scope

The block runs as an independent process (`python -m __NAME__`) and is consumed only through its published contracts. It shares no code with other blocks.

## Contracts

- `contracts/config.schema.json`: the configuration accepted by the loader. Unknown fields are rejected.
- `contracts/health.openapi.json`: `GET /health` returns 200 with `block`, `version`, `status` and `ready`. Other methods return 405 with `Allow: GET`; errors use `application/problem+json` (RFC 9457).

## Operational Limits

The scaffold keeps no state and has no dependency. Record here every limit the real capability introduces: delivery guarantees, what is kept only in memory and what a restart loses.
