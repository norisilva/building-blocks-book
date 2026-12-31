# Changelog

## 2.0.0

- Migrated routes, MCP tools, schema `block/2`, and code to English.
- Refactored into standardized Hexagonal Architecture with Repository and Search Strategy patterns.
- Added bilingual EN and PT-BR search and response localization.
- Added configurable reload modes, field weights, and JSON configuration schema.
- Breaking: the configuration file and the block descriptor schema are closed. Unknown keys are rejected at every level.
- Breaking: HTTP routing is strict. The undocumented `q` parameter is gone, undeclared parameters answer 400, an unsupported locale answers 422 and methods other than GET and HEAD answer 405 with `Allow`.
- Breaking: MCP requires `"jsonrpc": "2.0"` and a string or integer id. Parse errors are answered with `id: null`.
- Added `optional_dependencies` to the block descriptor schema.
- Added the complete OpenAPI 3.1 contract and the `extensions` section of the MCP contract, both checked against the running servers.
- The process exits with code 2 when a configured root does not exist at startup.
- Breaking: a descriptor is validated against `contracts/block.schema.json` at load time. One with a field of the wrong type or an unknown field is rejected alone and listed in `/health`, instead of being served in a response that broke the OpenAPI contract.
- Breaking: `rejected[].file` in `/health` is the path relative to the scanned root, such as `name/block.json`, and no longer an absolute server path.
