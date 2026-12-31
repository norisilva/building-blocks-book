# ADR-006 Transport Bridge Removal

Language - [English](006-transport-bridge-removal.md) | [Português (BR)](../../pt-br/adrs/006-transport-bridge-removal.md)

## Status

Accepted

## Context

Version 1 shipped a transport bridge tool. It was a separate process that served the same HTTP transport contract as `tools/local-transport` on top of the topics and queues of a local cloud emulator. The blocks themselves only spoke the HTTP contract, the bridge created its own resources instead of the ones declared by the Terraform modules, and it was the only piece that needed a third-party package.

## Decision

- The transport bridge is removed in version 2 and is not replaced by another process.
- Each event-driven block talks to the managed broker through its own outbound adapter `AwsSqsSnsTransport`, selected by `transport.backend = "aws_sqs_sns"` and fed with the queues, dead-letter queues, and topics created by the block Terraform module.
- `boto3` stays optional, is imported only inside `adapters/outbound/`, and is declared in `optional_dependencies` of the block descriptor.
- `tools/local-transport` remains the only transport process of the local mode.

## Consequences

- One hop and one process disappear from the cloud path, and the resources used at runtime are the ones the Terraform module provisions.
- The cloud adapter is duplicated in three blocks on purpose, following the zero shared code rule.
- The end-to-end challenge runs only against `tools/local-transport`. The cloud adapters are covered by tests with fake clients, not by a run against an emulator, so behaviour that only a real broker shows is not proven by this repository.
- Anyone who relied on the bridge to point the version 1 blocks at an emulator must move to the adapter configuration.
