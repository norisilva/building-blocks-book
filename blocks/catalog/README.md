# Catalog Building Block

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Purpose and Boundary

Indexes building block descriptors and exposes bilingual discovery and open contract retrieval over HTTP and MCP stdio. Does not act as a runtime service mesh or data plane proxy.

## Golden Path in 60 Seconds

```bash
cd blocks/catalog
python -m catalog
```

Query blocks in English or Portuguese over HTTP

```bash
curl "http://127.0.0.1:8100/v1/blocks?query=deduplication"
curl "http://127.0.0.1:8100/v1/blocks?query=duplicidade&locale=pt-BR"
```

Start MCP server for AI agents

```bash
python -m catalog mcp
```

## Customization Levels

| Level | Focus | Configuration Examples |
| --- | --- | --- |
| Basic | Golden Path defaults | Zero config required, weighted field search, bilingual EN and PT-BR indexing |
| Intermediate | Search and reload | `search.strategy`, `search.field_weights`, `search.extra_stopwords`, `reload.mode` |
| Advanced | Multi-root and MCP cache | `roots`, `mcp.cache_ttl_ms`, `mcp.cache_scope`, `mcp.default_locale` |

The configuration file is strict. An unknown key at any level, a value of the wrong type or a value outside its limit stops the process with exit code 2. The limits are in [contracts/config.schema.json](contracts/config.schema.json).

| Environment variable | Effect |
| --- | --- |
| `CATALOG_CONFIG` | Path of the JSON configuration file |
| `CATALOG_ROOTS` | Folders to scan, separated by the path separator of the operating system. Overrides `roots` |
| `CATALOG_HOST` | Listening address. Overrides `http.host` |
| `CATALOG_PORT` | Listening port from 0 to 65535. Overrides `http.port` |

## HTTP Rules

- Routes are exact. A trailing or duplicate slash answers 404.
- `/v1/blocks` accepts only `query`, `shape` and `locale`. `/health` accepts no parameter. The other routes accept only `locale`. An undeclared or repeated parameter answers 400.
- `locale` is `en` or `pt-BR`. Any other value, including an empty one, answers 422.
- HEAD answers like GET without the body. Every other method answers 405 with `Allow: GET, HEAD`.
- Every error is an RFC 9457 document served as `application/problem+json`, with one status per `type`.

## MCP Rules

- One JSON-RPC message per line over stdio. `jsonrpc` must be the string `2.0` and the id a string or an integer.
- A line that cannot be parsed, or a request without a usable id, is answered with `id: null`. Notifications and client responses are never answered.
- `initialize` answers the requested protocol version when the server supports it, and the legacy revision otherwise.
- Tool input schemas are closed. `get_contract` accepts `locale` and ignores it.
- Everything outside the legacy MCP revision is listed under `extensions` in [contracts/mcp.json](contracts/mcp.json).

## When to Use and When to Exit the Golden Path

- Use as the first step before building any cross-cutting capability.
- Do not place catalog lookups in the critical path of request or event processing.

## Contracts

- OpenAPI API - [contracts/openapi.json](contracts/openapi.json)
- Block Descriptor Schema - [contracts/block.schema.json](contracts/block.schema.json)
- Configuration Schema - [contracts/config.schema.json](contracts/config.schema.json)
- MCP Tool Contract - [contracts/mcp.json](contracts/mcp.json)

## Failure Modes and Recovery

- Malformed `block.json` descriptors are skipped individually and reported under `rejected` in `/health` with status `degraded`. Each one is named by its path relative to the scanned folder, never by an absolute server path.
- If zero valid descriptors load, `/health` returns 503 `unavailable` and keeps the health body shape.
- The process exits with code 2 at startup when the configuration is invalid or when a folder in `roots` does not exist. A folder that disappears later only degrades `/health`.
- The process exits with code 3 when the listening port is busy.

## Production Readiness Checklist

- Run `python -m bb verify` in CI to guarantee descriptor validity before publishing.
- Enable `reload.mode = "ttl"` when descriptors update dynamically on mounted volumes.
