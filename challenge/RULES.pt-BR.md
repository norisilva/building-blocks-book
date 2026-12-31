# Regras da Análise

Idioma - [English](RULES.md) | [Português (BR)](RULES.pt-BR.md)

A função `decide` em `challenge/skeleton/product/decision.py` avalia as regras nesta ordem exata. A primeira regra que casar decide.

| Ordem | Condição | Decisão | `reason` exato |
| --- | --- | --- | --- |
| 1 | `amount_cents == 0` | rejected | `zero amount` |
| 2 | `amount_cents > 100000` | rejected | `amount above limit` |
| 3 | `origin_channel == "channel-c"` e `amount_cents > 50000` | rejected | `amount above channel limit` |
| 4 | qualquer outro pedido | approved | `within limit` |
