# Specification - Catalog Block v2.0.0

Language - [English](SPEC.md) | [Português (BR)](SPEC.pt-BR.md)

## Functional Scope

- Load and validate `block.json` descriptors across one or more roots.
- Search blocks using English or Portuguese keywords via `GET /v1/blocks` and MCP `search_blocks`.
- Return localized full descriptors via `GET /v1/blocks/{name}` and MCP `describe_block`.
- Return declared JSON contracts via `GET /v1/blocks/{name}/contracts/{contract}` and MCP `get_contract`.

## Interface Guarantees

- HTTP routes, parameters, statuses, headers and bodies are the ones declared in `contracts/openapi.json`. A contract test drives the real server against that file.
- Supported locales are `en` and `pt-BR`. An unsupported locale is an error, 422 over HTTP and a tool error over MCP, and never a silent fallback to English.
- Search ignores case and accents, so `catalogo` and `catálogo` return the same blocks.
- MCP runs over stdio only. The non-standard surface is declared under `extensions` in `contracts/mcp.json`.

## Failure Behaviour

- A descriptor or contract that is not UTF-8, not strict JSON, nested too deeply or of the wrong shape is rejected alone. The other descriptors keep being served and the rejected one appears under `rejected` in `/health`.
- With no valid descriptor, `/health` answers 503 and the search routes answer an empty list.
- A configuration error or a missing root at startup ends the process with exit code 2.
- In HTTP mode the server stops cleanly on SIGTERM, on Ctrl+C and, on Windows, on Ctrl+Break: it stops accepting connections, closes the listening socket and exits with code 0. A request being answered at that moment is not drained. MCP mode ends when stdin closes.

## Operational Limits

- The catalog is a read-only discovery plane. It is not a runtime registry and holds no state besides the snapshot in memory.
- With `reload.mode = "startup"` a changed descriptor is visible only after a restart. With `ttl` it is visible after at most `reload.ttl_seconds`.
- Every descriptor is validated against `contracts/block.schema.json` at load time, on each reload. One that breaks the schema is rejected alone, and the reason in `/health` names up to three of the offending fields. The validator covers only the keywords that schema uses.
- The standard library collapses a leading double slash before routing, so `//health` answers like `/health`.
