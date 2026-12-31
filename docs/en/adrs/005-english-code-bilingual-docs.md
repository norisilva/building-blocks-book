# ADR-005 English Codebase and Bilingual Documentation

Language - [English](005-english-code-bilingual-docs.md) | [Português (BR)](../../pt-br/adrs/005-english-code-bilingual-docs.md)

## Status

Accepted

## Context

Version 1 used Portuguese for directories, code identifiers, HTTP endpoints, JSON fields, and Terraform resources, limiting international readability and diverging from industry engineering standards.

## Decision

- All source code, directory names, contracts, HTTP paths, CloudEvents attributes, environment variables, structured logs, MCP tool names, tests, and Terraform resources are written in English.
- All human-facing documentation is maintained in parallel in English and Brazilian Portuguese.
- Block descriptors `block.json` store canonical English metadata plus `i18n.pt-BR` fields and bilingual search keywords so both English and Portuguese queries work natively in HTTP and MCP discovery.
- `tools/verifier` checks documentation parity via rule `R12` and bilingual descriptor coverage via rule `R16`.

## Consequences

- International engineers can adopt the repository directly while Portuguese-speaking book readers keep first-class documentation and search support.
