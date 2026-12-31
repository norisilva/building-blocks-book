# Architecture Reference v2.0.0

Language - [English](architecture.md) | [Português (BR)](../pt-br/architecture.md)

## Core Tenet

No building block imports code from another building block or from a shared runtime library. Every cross-block interaction happens strictly over versioned open contracts in runtime. Inside every block, however, a standardized Hexagonal Architecture governs module boundaries.

## Internal Hexagonal Blueprint

Every block in `blocks/<name>/` enforces strict dependency direction verified automatically by `tools/verifier` rule `R11`

- `domain/` - Pure models, policies, specifications, transform pipelines, CloudEvent builders, and explicit resilience state machine. Zero imports from outer layers.
- `ports/` - `typing.Protocol` interfaces defining outbound contracts such as `KeyRepository`, `EventTransportPort`, `DestinationPort`, `IdempotencyPort`, and `CatalogRepository`.
- `application/` - Services and event workers orchestrating `domain/` and `ports/`. Zero imports from `adapters/`.
- `adapters/inbound/` - HTTP REST servers, `/health` probes, and MCP stdio JSON-RPC server.
- `adapters/outbound/` - SQLite, in-memory, HTTP clients, and optional AWS DynamoDB and SQS/SNS adapters consuming the Terraform modules.
- `config/` - Schema-backed configuration loading with safe defaults and environment variable precedence.
- `bootstrap.py` - Single Composition Root wiring concrete adapters via Factory functions.

## Design Patterns Applied

- **Ports and Adapters plus Composition Root** across all five blocks.
- **Repository Pattern** in `idempotency` and `catalog`.
- **Strategy Pattern** for search ranking, backoff curves, and field transforms.
- **Specification Pattern** for composite `when` predicates in `ingestion`, `distributor`, and `communication`.
- **Explicit State Machine** governing `STARTING`, `READY`, `PAUSED`, and `RECOVERING_SINGLE` worker phases.
- **Builder Pattern** for deterministic CloudEvents 1.0 envelopes and W3C `traceparent` continuation.
- **Factory Pattern** selecting local or AWS outbound adapters purely from configuration.

## Operational Limits

- **Delivery is at-least-once.** A message can reach a worker, the product, or a downstream topic more than once. Event ids are deterministic so that a repetition carries the same id, and every consumer must deduplicate by it.
- **Single-read protection lives in memory.** After a failure a worker reads one message at a time so that a poison message does not spend the deliveries of its neighbours. That mark is not persisted. After a restart the worker reads full batches again, and healthy messages behind the poison one lose one more delivery each.
- **A restart during a pause spends deliveries.** Messages already leased when a dependency went down return to the queue with their delivery count increased. Enough restarts while the dependency stays down can move healthy messages to the dead-letter queue without ever being processed.
- **Reading one message per batch narrows the loss and does not remove it.** The message at the head of the queue still pays one delivery per restart.
- **Dead letters need an owner.** The blocks count and expose them on `/health`, and draining or requeueing them is an operator decision.
