# ADR-004 Customization Levels and Golden Path Presets

Language - [English](004-customization-and-presets.md) | [Português (BR)](../../pt-br/adrs/004-customization-and-presets.md)

## Status

Accepted

## Context

Version 1 had minimal configuration flexibility. Terraform modules exposed only two to five variables, communication channels were hardcoded to three enum values, routing rules supported only simple equality, and idempotency and catalog blocks lacked configuration files.

## Decision

All building blocks follow the principle Opinionated by Default, Extensible by Design

- Application level customization provides safe Golden Path defaults plus rich declarative configuration covering field transform pipelines, composite Specification rules, dynamic communication channels, configurable idempotency keys, and pluggable storage and transport backends.
- Terraform modules across `idempotency`, `ingestion`, `distributor`, and `communication` provide `profile` presets `dev`, `standard`, and `production` combined with granular variable overrides for encryption, retention, capacity, filtering, IAM policies, DLQs, tags, and alarms.
- A unified platform CLI `python -m bb` codifies both Consumer and Producer Golden Paths.

## Consequences

- Consumers start in minutes with zero boilerplate and scale to production requirements without forking block source code.
