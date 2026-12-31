# Distributor Building Block

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Purpose and Boundary

Consumes events from one or more source topics, evaluates composite Specification predicates, projects stripped domain payloads with optional transform pipelines, and fans them out to N static or allowlisted dynamic target topics.

## Golden Path in 60 Seconds

```bash
cd blocks/distributor
python -m distributor --config examples/minimal.config.json
```

The worker answers `GET /health` on `127.0.0.1:8130`. Treat only HTTP 200 as ready.

## Customization Levels

| Level | Focus | Configuration Examples |
| --- | --- | --- |
| Basic | Golden Path defaults | Single `source`, static `targets`, safe exponential pause |
| Intermediate | Rules and projections | Composite `when` Specification, `$transforms`, `sources` multi-topic, `on_missing_field`, `topic_template` with `allowed_topics` |
| Advanced | Cloud transport and IaC | `transport.backend = "aws_sqs_sns"` wired to [terraform/main.tf](terraform/main.tf) `profile = "production"` |

A target has either a fixed `topic` or a `topic_template` with `allowed_topics`, never both. A target topic cannot be a source topic. Unknown keys are rejected at every level of the configuration.

### Environment Variables

| Variable | Effect |
| --- | --- |
| `DISTRIBUTOR_CONFIG` | Path of the configuration file when `--config` is not given |
| `DISTRIBUTOR_HOST` | Health server host, default `127.0.0.1` |
| `DISTRIBUTOR_PORT` | Health server port, default `8130` |
| `DISTRIBUTOR_TRANSPORT_BACKEND` | Overrides `transport.backend` (`http` or `aws_sqs_sns`) |
| `TRANSPORT_URL` | Overrides `transport.url` of the `http` backend |
| `AWS_REGION` | Overrides `transport.aws_region` |
| `AWS_ENDPOINT_URL` | Overrides `transport.aws_endpoint_url` |

### AWS Transport

The `aws_sqs_sns` backend needs the optional dependency `boto3`; the block fails at start with a configuration error when it is missing.

| Setting | Meaning |
| --- | --- |
| `transport.queue_urls` | SQS queue URL of each source topic, required |
| `transport.dlq_urls` | Dead-letter queue URL of each source topic, required; a permanent rejection copies the unchanged body there with the attribute `rejectionreason` and deletes the message |
| `transport.topic_arns` | SNS topic ARN of each fixed or allowed target topic |
| `transport.local_emulator` | Boolean, default `false`; only `true` enables dummy credentials for a local emulator. `AWS_ENDPOINT_URL` alone never does |
| `polling.max_messages` | At most 10 with this backend |

### Terraform Module

The module in [terraform/](terraform/) creates the subscription queue, its dead-letter path and the IAM policy. The output `block_transport_config` has the shape of the `transport` section, with `queue_urls`, `dlq_urls` and `topic_arns`.

| Input | Rule |
| --- | --- |
| `name_prefix` | Restricted charset; the composed queue name must fit the 80 characters of SQS |
| `source_topic_arn`, `target_topic_arns` | Full SNS topic ARNs, without wildcards and without `.fifo` |
| `create_dlq` | When `false`, `dead_letter_target_arn` is required, so the queue always has a dead-letter path |
| `dead_letter_target_arn` | ARN of an existing SQS dead-letter queue; the block policy grants `sqs:SendMessage` on it |
| `dlq_retention_seconds` | Not shorter than the retention of the main queue |
| `alarm_actions` | Required when alarms are enabled, which the `production` profile does by default |
| `kms_master_key_id` | A KMS key ARN, aliases are rejected; SQS managed encryption is then left unset |
| `runtime_topic_names` | Maps an SNS topic name to the topic name used in the runtime configuration; one runtime name stands for one queue and one topic ARN, and two topics mapped to the same name are rejected |

The `dev` profile keeps the provider default for queue encryption.

## When to Use and When to Exit the Golden Path

- Use to strip PII and fan out domain facts to accounting, analytics, audit, or regional topics.
- Exit when notifications require channel templates and recipient lookup, which belong in `communication`.

## Contracts

- AsyncAPI events - [contracts/asyncapi.json](contracts/asyncapi.json)
- Health probe OpenAPI - [contracts/health.openapi.json](contracts/health.openapi.json)
- Configuration JSON Schema - [contracts/config.schema.json](contracts/config.schema.json)
- The schema does not express every rule: the loader also refuses duplicate target names, a target that publishes to a source topic, `resilience.initial_pause_seconds` above `resilience.max_pause_seconds`, missing AWS entries per topic and a `when` regular expression over its cost budget. The full list is in [SPEC.md](SPEC.md).
- Configuration is trusted input. The regular expression check is a conservative static cost budget against accidental catastrophic patterns, not a guarantee against every pattern. Rejected: inline comments `(?#...)`, the verbose flag `(?x)`, backreferences, conditional groups, lookahead and lookbehind, a `*`, `+`, `?` or `{m,n}` applied to a group, a repetition of a body that can match the empty string, groups nested deeper than 8 levels, and any pattern whose estimated cost is over the budget of 2000000, which no unbounded `*`, `+` or `{n,}` fits. Ordinary rejected patterns and their rewrite: `error.*timeout` becomes `^.{0,100}error.{0,40}timeout`; `^[a-z]+-[0-9]+$` becomes `^[a-z]{1,32}-[0-9]{1,12}$`; `(\w+\s?)+$` becomes `^[\w\s]{1,200}$`. The rule of thumb is to anchor the pattern and bound each quantifier. The slowest accepted pattern measured took about 0.035 s on a 4096-character value: the worst case found by directed search and fuzzing, not a proven maximum.

## Failure Modes and Recovery

- Missing fields trigger `dead_letter`, `skip_target`, or `use_null` according to target `on_missing_field`.
- A message that cannot be projected, serialized or published within 262144 bytes is rejected alone; nothing of it is published and the rest of the batch continues.
- A transient transport error pauses only the failing source with exponential backoff; the other sources keep flowing. After the pause the source is read one message at a time until it recovers.
- A content rejection by the broker is permanent: the message goes to the dead-letter path without a pause.
- A transport configuration error, such as denied access or a missing queue, is logged at level `error` and keeps the source paused.
- `/health` answers HTTP 503 with status `unavailable` until every source is subscribed and whenever a source transport fails. It answers HTTP 200 with `ok`, or with `degraded` during a pause or the single-read recovery.
- On SIGTERM the worker stops polling, interrupts a pause and closes the health server.

## Production Readiness Checklist

- Provision SQS queue, DLQ, SNS subscription, and scoped publish IAM policy using Terraform `profile = "production"`.
- Copy `block_transport_config` into the `transport` section and keep `transport.local_emulator` at `false`.
- Always define `allowed_topics` when enabling `topic_template`.
- Make every consumer of the target topics idempotent on the event `id`: delivery is at-least-once.
