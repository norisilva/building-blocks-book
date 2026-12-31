# Specification - Communication Block v2.0.0

Language - [English](SPEC.md) | [Português (BR)](SPEC.pt-BR.md)

## Functional Scope

- Declare arbitrary notification channels with `recipient_path`, `format`, `max_length`, and `metadata`.
- Match events against composite Specification rules using `first_match` or `all_matches`.
- Render versioned channel templates supporting safe filter chains.
- Publish one CloudEvents dispatch request per matched channel with present recipient.

## Operational Limits

- Delivery is at least once. An event can be processed again after an expired receipt or a failed publish, and the dispatch `id` is deterministic, so consumers must deduplicate by `id`.
- A restart during a pause spends deliveries: the messages returned to the queue count one more delivery each time, and reach the dead-letter queue when `max_deliveries` is exhausted.
- The single-read protection used during recovery is kept in memory. After a restart the worker reads full batches again.
- An expired receipt on acknowledgement is logged and not counted as acknowledged; the message is delivered again.
- A dispatch is limited to 262144 bytes of UTF-8. All dispatches of an event are checked before the first publish.
- A `when` rule has a maximum depth of 16. A `regex` pattern has up to 256 characters, and values longer than 4096 characters do not match. The loader also applies a conservative static cost budget to each pattern. It protects operator-written configuration, which is trusted input, from an accidental catastrophic pattern. It is not a guarantee against every pattern or of a time limit. The check walks the parsed pattern and computes starts times choices times length on a value of 4096 characters: starts is 1 when the pattern begins with `^` or `\A` (without the multiline flag) and 4096 otherwise; choices multiplies the span of every variable quantifier and the number of alternatives of every alternation; length counts the steps the pattern can take: one for each character it can consume, one for each entry into a capturing or atomic group and one for each iteration of a repetition of anything other than one character. A pattern above 2000000 is refused. The slowest accepted pattern measured took about 0.04 s on a value of 4096 characters (Python 3.11 and 3.15, on the development machine). That is the worst case found by directed search and fuzzing, not a proven maximum. Refused outright: inline comments (`(?#...)`), verbose mode (`(?x)`), backreferences, conditional groups, lookahead and lookbehind, and a variable repetition (`*`, `+`, `?`, `{m,n}`, `{n,}`) of anything other than one character or character class, a repetition of something that can match the empty string (such as `(?:\b){3}` or `(a?){3}`), and groups nested more than 8 levels deep. A fixed repetition such as `{3}` may wrap a group. In practice an unbounded quantifier (`*`, `+`, `{n,}`) does not fit, even in an anchored pattern; a bounded one such as `{1,64}` fits anywhere, and an anchored pattern takes one up to about `{0,1400}`. Ordinary patterns that are refused, each with a rewrite that loads: `.*error.*` becomes `error`; `^\d+(\.\d+)?$` becomes `^\d{1,12}(\.\d{1,6}|)$`; `[a-z]+@example\.com` becomes `^[a-z]{1,64}@example\.com$`; `^order-.*$` becomes `^order-.{0,400}$`. The error message names the reason and the rewrite.
- The schema in `contracts/config.schema.json` cannot express some rules that the loader enforces, so a file that passes the schema can still be refused at startup: `output.topic` differs from `source.topic`; `initial_pause_seconds` is not above `max_pause_seconds`; every name in `rules[].channels` is declared in `channels`; `templates_dir` resolves inside the folder of the configuration file unless `allow_external_templates_dir` is `true`; backend `aws_sqs_sns` needs `queue_urls` and `dlq_urls` for `source.topic` and `topic_arns` for `output.topic`; the `regex` budget above.
- With `on_no_subscriber = "reject"` an output topic without subscribers pauses the worker and returns the batch to the queue.
