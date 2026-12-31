# Customization Guide

Language - [English](customization-guide.md) | [Português (BR)](../pt-br/customization-guide.md)

Every building block follows Opinionated by Default and Extensible by Design across three progressive layers.

## Layer 1 - Application Configuration

- `idempotency` - Configure `storage.backend`, `key_policy`, `ttl_policy`, `http`, and `observability` via `contracts/config.schema.json`.
- `catalog` - Configure `roots`, `search.strategy`, `search.field_weights`, `reload.mode`, and `mcp` cache settings.
- `ingestion` - Use declarative mapper pipelines `$transforms`, `$coalesce`, `$concat`, input Specification filters `when`, per-topic polling and visibility overrides, custom destination `headers`, and business-key deduplication via `idempotency.key_path`.
- `distributor` - Use multiple `sources`, composite `when` Specifications, mapper transforms, `on_missing_field` policies, and dynamic routing with `topic_template` restricted to the `allowed_topics` allowlist.
- `communication` - Declare arbitrary notification `channels` with recipient paths, formats, max lengths, and metadata, choose `first_match` or `all_matches`, and apply template filters such as `upper`, `lower`, `currency_cents`, `default`, and `truncate`.

## Layer 2 - Terraform Modules with Profiles and Overrides

All four infrastructure modules in `blocks/*/terraform/` accept `profile = "dev" | "standard" | "production"` plus granular variable overrides

- `idempotency/terraform` - Variables covering billing mode, provisioned capacities, TTL, PITR, deletion protection, KMS encryption, table class, streams, IAM toggles, alarms, and tags.
- `ingestion/terraform` - Per-topic object map supporting visibility timeout, redrive count, retention, long polling, delay, DLQ toggles, SNS filter policies, KMS or SQS SSE, output publish IAM policies, alarms, and tags.
- `distributor/terraform` and `communication/terraform` - Full SQS subscription queue, DLQ, SNS subscription with filter policy, scoped read and publish IAM policies, encryption, alarms, and tags.

## Layer 3 - Pluggable Outbound Adapters

Swap `storage.backend = "dynamodb"` in `idempotency` or `transport.backend = "aws_sqs_sns"` in event-driven blocks to connect directly to resources provisioned by the Terraform modules without changing domain code.

The authoritative list of inputs of each module is its `variables.tf`. FIFO queues are not supported by these modules.
