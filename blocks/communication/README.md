# Communication Building Block

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Purpose and Boundary

Consumes domain events, evaluates composite Specification rules, renders versioned templates with safe filters across user-declared channels, and publishes dispatch requests. Does not hold provider credentials or send external network messages directly.

## Golden Path in 60 Seconds

```bash
cd blocks/communication
python -m communication --config examples/minimal.config.json
```

## Customization Levels

| Level | Focus | Configuration Examples |
| --- | --- | --- |
| Basic | Golden Path defaults | Standard email, SMS, WhatsApp channels, `first_match`, safe exponential pause |
| Intermediate | Dynamic channels and filters | Custom channels such as `push`, `slack`, `webhook`, per-channel `max_length` (up to 100000) and `metadata`, template filters `upper`, `currency_cents`, `default`, `truncate`, `match_strategy = "all_matches"`, `output.on_no_subscriber` |
| Advanced | Cloud transport and IaC | `transport.backend = "aws_sqs_sns"` with `transport.queue_urls`, `transport.dlq_urls`, `transport.topic_arns`, wired to [terraform/main.tf](terraform/main.tf) `profile = "production"` |

## Configuration Rules

- Unknown keys are rejected at every nesting level, and boolean fields accept only `true` or `false`. The loader and [contracts/config.schema.json](contracts/config.schema.json) give the same verdict.
- `templates_dir` must stay inside the folder of the configuration file. Set `allow_external_templates_dir` to `true` to accept an absolute path or a path that leaves that folder.
- A `when` rule nests up to 16 levels. The `regex` operator accepts patterns up to 256 characters, and a value longer than 4096 characters does not match. The loader also applies a conservative static cost budget to each pattern. It protects operator-written configuration, which is trusted input, from an accidental catastrophic pattern. It is not a guarantee against every pattern or of a time limit. The check walks the parsed pattern and computes starts times choices times length on a value of 4096 characters: starts is 1 when the pattern begins with `^` or `\A` (without the multiline flag) and 4096 otherwise; choices multiplies the span of every variable quantifier and the number of alternatives of every alternation; length counts the steps the pattern can take: one for each character it can consume, one for each entry into a capturing or atomic group and one for each iteration of a repetition of anything other than one character. A pattern above 2000000 is refused. The slowest accepted pattern measured took about 0.04 s on a value of 4096 characters (Python 3.11 and 3.15, on the development machine). That is the worst case found by directed search and fuzzing, not a proven maximum. Refused outright: inline comments (`(?#...)`), verbose mode (`(?x)`), backreferences, conditional groups, lookahead and lookbehind, and a variable repetition (`*`, `+`, `?`, `{m,n}`, `{n,}`) of anything other than one character or character class, a repetition of something that can match the empty string (such as `(?:\b){3}` or `(a?){3}`), and groups nested more than 8 levels deep. A fixed repetition such as `{3}` may wrap a group. In practice an unbounded quantifier (`*`, `+`, `{n,}`) does not fit, even in an anchored pattern; a bounded one such as `{1,64}` fits anywhere, and an anchored pattern takes one up to about `{0,1400}`. Ordinary patterns that are refused, each with a rewrite that loads: `.*error.*` becomes `error`; `^\d+(\.\d+)?$` becomes `^\d{1,12}(\.\d{1,6}|)$`; `[a-z]+@example\.com` becomes `^[a-z]{1,64}@example\.com$`; `^order-.*$` becomes `^order-.{0,400}$`. The error message names the reason and the rewrite.
- The schema in `contracts/config.schema.json` cannot express some rules that the loader enforces, so a file that passes the schema can still be refused at startup: `output.topic` differs from `source.topic`; `initial_pause_seconds` is not above `max_pause_seconds`; every name in `rules[].channels` is declared in `channels`; `templates_dir` resolves inside the folder of the configuration file unless `allow_external_templates_dir` is `true`; backend `aws_sqs_sns` needs `queue_urls` and `dlq_urls` for `source.topic` and `topic_arns` for `output.topic`; the `regex` budget above.
- `aws_sqs_sns` requires `transport.queue_urls` and `transport.dlq_urls` for the source topic and `transport.topic_arns` for the output topic. The Terraform output `block_transport_config` has that shape.
- `transport.local_emulator` set to `true` enables placeholder credentials for a local emulator. It is `false` by default, and an endpoint URL alone never implies credentials.
- Terraform inputs: `kms_master_key_id` accepts only a KMS key ARN, `create_dlq = false` requires `dead_letter_target_arn`, and `alarm_actions` is required when alarms are enabled.

## Environment Variables

| Variable | Effect |
| --- | --- |
| `COMMUNICATION_CONFIG` | Path of the configuration file when `--config` is not given |
| `COMMUNICATION_HOST` | Host of the health server |
| `COMMUNICATION_PORT` | Port of the health server |
| `COMMUNICATION_TRANSPORT_BACKEND` | Overrides `transport.backend` |
| `TRANSPORT_URL` | Overrides the URL of the local HTTP transport |
| `AWS_REGION` | Overrides `transport.aws_region` |
| `AWS_ENDPOINT_URL` | Overrides `transport.aws_endpoint_url` |

## When to Use and When to Exit the Golden Path

- Use to decouple notification content, channel limits, and rule selection from core business code.
- Exit when real-time interactive chat or synchronous third-party provider delivery confirmation is needed.

## Contracts

- AsyncAPI 3.0 events, CloudEvents 1.0 envelope with its extensions - [contracts/asyncapi.json](contracts/asyncapi.json)
- Configuration JSON Schema - [contracts/config.schema.json](contracts/config.schema.json)
- Health OpenAPI 3.1 - [contracts/health.openapi.json](contracts/health.openapi.json)

## Failure Modes and Recovery

- Missing recipients skip only that channel.
- Missing template variables or length overflows follow `on_missing_variable` with `dead_letter` or `skip_channel`.
- A message that cannot be processed is rejected alone: it goes to the dead-letter queue and the rest of the batch continues. An event whose `data` is absent or is not an object is one of them, with the reason `event missing object data`.
- Every dispatch of an event is rendered and checked against 262144 bytes of UTF-8 before the first publish, so an oversized dispatch publishes nothing.
- A transport outage pauses polling with delays of 1, 2, 4 seconds up to the ceiling, then recovers one message at a time.
- `/health` answers 503 with `unavailable` until the first subscription succeeds and while the transport is down, 200 with `degraded` during a pause or recovery, and 200 with `ok` otherwise.
- On AWS a permanent rejection copies the message to `transport.dlq_urls` with the attribute `rejectionreason` and then deletes it from the queue.
- Delivery is at least once and dispatch ids are deterministic, so the consumer of the dispatch topic deduplicates by `id`.

## Production Readiness Checklist

- Provision SQS queue, DLQ, SNS subscription, and IAM policies with Terraform `profile = "production"`.
- Bump semantic version in `template.json` whenever message text changes.
- Wait for `/health` to answer 200 before treating the block as ready, and alert on messages in the DLQ.
