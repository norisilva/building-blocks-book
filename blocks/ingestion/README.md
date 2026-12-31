# Ingestion Building Block

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Purpose and Boundary

Runs alongside a product instance to consume multiple heterogeneous input topics, transform payloads into canonical CloudEvents, stamp W3C trace context, enforce optional idempotency, deliver to the product over HTTP, and publish resulting decisions. Contains zero product business rules.

## Golden Path in 60 Seconds

```bash
cd blocks/ingestion
python -m ingestion --config examples/minimal.config.json
```

The block needs only the Python standard library. `boto3` is an optional dependency, imported only when `transport.backend` is `aws_sqs_sns`.

## Customization Levels

| Level | Focus | Configuration Examples |
| --- | --- | --- |
| Basic | Golden Path defaults | Declarative `mapping`, default exponential backoff, local HTTP transport |
| Intermediate | Transforms and resilience | `$transforms`, `$coalesce`, `$concat`, `when` filter (including the `regex` operator), `subject`, `idempotency.key_path`, per-topic overrides, `destination.headers` |
| Advanced | Cloud transport and IaC | `transport.backend = "aws_sqs_sns"` wired to [terraform/main.tf](terraform/main.tf) `profile = "production"`; see [examples/aws.config.json](examples/aws.config.json) |

`subject` is a source path. When a mapping field reads the same path, the subject is the transformed value of that field (the first one in document order); otherwise it is the source value.

## Configuration

The loader rejects unknown keys at every level and agrees with [contracts/config.schema.json](contracts/config.schema.json).

| Environment variable | Effect |
| --- | --- |
| `INGESTION_CONFIG` | Path of the configuration file when `--config` is not given |
| `INGESTION_HOST` | Bind address of the health server (default `127.0.0.1`) |
| `INGESTION_PORT` | Port of the health server (default `8110`) |
| `INGESTION_TRANSPORT_BACKEND` | Overrides `transport.backend` (`http` or `aws_sqs_sns`) |
| `TRANSPORT_URL` | Overrides `transport.url` of the local HTTP transport |
| `AWS_REGION` | Overrides `transport.aws_region` |
| `AWS_ENDPOINT_URL` | Overrides `transport.aws_endpoint_url` |

| AWS key | Meaning |
| --- | --- |
| `transport.queue_urls` | SQS queue URL per input topic name (required for every input) |
| `transport.dlq_urls` | Dead-letter queue URL per input topic name (required for every input); a permanent rejection sends the unchanged body there with the attribute `rejectionreason` and then deletes the message |
| `transport.topic_arns` | SNS topic ARN per output topic name (required for `output.topic`) |
| `transport.local_emulator` | Boolean, default `false`. Only when `true` the adapter uses fixed emulator credentials; an endpoint URL alone never does |

The Terraform output `block_transport_config` has this shape. The input `runtime_topic_names` maps an SNS topic name to the runtime topic name; one runtime name stands for one queue and one topic ARN, so a second filtered queue on the same SNS topic goes in a separate module instance. On AWS `polling.max_messages` is limited to 10 and reads are long polls of `polling.wait_seconds` rounded up, between 1 and 20 seconds. Messages above 262144 bytes are rejected before publishing.

## When to Use and When to Exit the Golden Path

- Use whenever a product ingests multiple event schemas and requires standardized deduplication and isolation.
- Exit when no synchronous product endpoint is called and pure fan-out routing suffices.

## Contracts

- AsyncAPI events - [contracts/asyncapi.json](contracts/asyncapi.json)
- Destination OpenAPI - [contracts/destination.openapi.json](contracts/destination.openapi.json)
- Health OpenAPI - [contracts/health.openapi.json](contracts/health.openapi.json)
- Configuration JSON Schema - [contracts/config.schema.json](contracts/config.schema.json)

## Failure Modes and Recovery

- Mapping failures, product HTTP 422, an invalid message body, an output the broker rejects as content, or an unexpected error in one message dead-letter only that message; the rest of the batch continues.
- A product or idempotency outage moves the resilience state machine to `paused`. The worker holds the failed message: it extends the lease of that receipt without counting a delivery, waits the pause and the `/health` probe, and retries the same message until it is acknowledged or rejected for a permanent cause. The rest of the batch returns to the queue. When the lease cannot be extended the message returns to the queue too, and the worker resumes in `recovering_single` mode, reading one message at a time until one is acknowledged. While a message is held the worker processes nothing else; the limits are in [SPEC.md](SPEC.md).
- `/health` answers 503 with `unavailable` until every input is subscribed and while the transport or the destination is down; 200 with `ok` or `degraded` otherwise. Do not make the product wait for this probe if the product is also what the probe waits for.
- Delivery is at-least-once. Operational limits are listed in [SPEC.md](SPEC.md).
- A `when` regex loads only when a static estimate of its matching cost fits a budget; it is a budget for trusted configuration, not a guarantee. The slowest accepted pattern found by directed search and fuzzing took 0.33 s on a 4096-character value, which is not a proven maximum. The rules and the rewrites are in [SPEC.md](SPEC.md).

## Production Readiness Checklist

- Provision SQS queues, DLQs, SNS subscriptions, and IAM policies with Terraform `profile = "production"`.
- Ensure `destination.timeout_seconds` stays strictly below every visibility timeout, including per-input overrides.
- Configure `idempotency.key_path` when business-key deduplication is preferred over envelope ID.
- Make the product and the consumers of the output topic idempotent by event `id`.
