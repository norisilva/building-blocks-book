# Changelog

## 2.0.0

- Migrated package, configuration, templates, events, and logs to English.
- Removed hardcoded channel enum in favor of user-declared dynamic `channels`.
- Added Specification rules, `all_matches` mode, template filter pipelines, explicit Resilience State Machine, optional AWS SQS/SNS adapter, and Terraform module.
- Hardened after the audit: per-message rejection, validation of every dispatch before the first publish, typed transport errors, strict configuration with a schema that matches the loader, safe `regex` rules, and `templates_dir` confined to the configuration folder.
- Second audit round: a `regex` pattern that could backtrack polynomially (adjacent unbounded quantifiers) is rejected by a step budget.
- Third audit round: the `regex` check reads the parser tree and budgets cost (start positions, choices and pattern length); inline comments and verbose mode are rejected and an unreadable pattern is a configuration error. An event without object `data` goes to the dead-letter queue. The console break signal stops the worker cleanly on Windows.
- Fourth audit round: the `regex` check uses one cost model (starts times choices times length on the parser tree, budget 20000000). Lookahead, lookbehind, conditional groups and a variable repetition of a group are refused; an unbounded quantifier now needs an anchored pattern. Patterns that loaded before, such as `[a-z]+@example\.com` or `^\d+(\.\d+)?$`, must be rewritten with an anchor and bounded quantifiers.
- Fifth audit round: the `regex` check refuses a repetition of something that can match the empty string and groups nested more than 8 levels deep, and charges one step for each group entry and for each iteration of a repeated group. The budget drops from 20000000 to 2000000, so an unbounded quantifier (`*`, `+`, `{n,}`) no longer loads even in an anchored pattern: `^order-.*$` must become `^order-.{0,400}$`.
- AWS adapter: permanent rejection through `transport.dlq_urls`, explicit `transport.local_emulator`, 262144 byte limit, long polling.
- `/health` answers 503 `unavailable` when the worker is not ready or the transport is down; contract in `contracts/health.openapi.json`.
- Complete AsyncAPI 3.0 contract; `subject` and `dedupverified` are forwarded only when they have the declared type.
