# Analysis Rules

Language - [English](RULES.md) | [Português (BR)](RULES.pt-BR.md)

The function `decide` in `challenge/skeleton/product/decision.py` evaluates rules in this exact order. The first matching rule decides.

| Order | Condition | Decision | Exact `reason` |
| --- | --- | --- | --- |
| 1 | `amount_cents == 0` | rejected | `zero amount` |
| 2 | `amount_cents > 100000` | rejected | `amount above limit` |
| 3 | `origin_channel == "channel-c"` and `amount_cents > 50000` | rejected | `amount above channel limit` |
| 4 | any other order | approved | `within limit` |
