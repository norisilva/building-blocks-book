# ADR-001 Building Block Definition

Language - [English](001-building-block-definition.md) | [Português (BR)](../../pt-br/adrs/001-building-block-definition.md)

## Status

Accepted

## Context

Teams often confuse building blocks with shared code libraries or monolithic services. Shared libraries introduce compile-time coupling and coordinated upgrades across consumers.

## Decision

A building block in this repository is a reusable business or cross-cutting capability that is

- Packaged, versioned, and governed as an internal product.
- Consumed exclusively through explicit open contracts such as OpenAPI, AsyncAPI, JSON Schema, and MCP.
- Independently deployable with zero compile-time code imports between blocks.
- Portable by default in local mode, with any cloud-provider dependency explicitly documented in `terraform/PORTABILITY-EXCEPTION.md`.

## Consequences

- Each block owns its process, contracts, tests, descriptor, and infrastructure module.
- Small utility logic repeated across blocks is preferred over a shared code library.
- Contract breaking changes require a major semantic version bump.
