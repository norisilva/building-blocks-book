# ADR-003 Hexagonal Blueprint and Design Patterns

Language - [English](003-hexagonal-blueprint.md) | [Português (BR)](../../pt-br/adrs/003-hexagonal-blueprint.md)

## Status

Accepted

## Context

Version 1 kept blocks independent from each other, but internal structures diverged significantly across blocks. Dependencies were instantiated inside business loops, HTTP handlers mixed transport and domain validation, and resilience state relied on scattered booleans.

## Decision

Every building block adopts a standardized internal Hexagonal Architecture with strict AST-verified boundaries

- `domain/` holds pure entities, value objects, errors, specifications, and domain services.
- `ports/` defines typed `Protocol` interfaces for inbound and outbound contracts.
- `application/` orchestrates use cases, event worker loops, and resilience state machines using only `domain/` and `ports/`.
- `adapters/` contains concrete inbound HTTP/MCP servers and outbound SQLite, HTTP, and optional AWS implementations.
- `config/` handles schema-backed configuration loading and validation.
- `bootstrap.py` serves as the single Composition Root using Factory patterns to wire concrete adapters.

Core design patterns applied consistently include Repository, Strategy, Specification, Builder, Chain of Responsibility, State Machine, Adapter, and Factory.

## Consequences

- Every block looks and behaves consistently for developers and agents.
- Cloud adapters such as DynamoDB and SQS/SNS plug into the exact same ports used by local SQLite and HTTP transport without touching domain logic.
- `tools/verifier` enforces layer isolation via rule `R11`.
