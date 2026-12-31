# Desenho do Desafio

Idioma - [English](../en/challenge-design.md) | [Português (BR)](challenge-design.md)

O desafio demonstra a tese do livro de forma empírica. Um produto novo recebe pedidos de três tópicos heterogêneos, aplica deduplicação, avalia regras de limite, envia projeções sem dados pessoais para contabilidade e analítico e gera pedidos de notificação multicanal.

## Contabilidade do Conjunto de Exemplos

Os 17 eventos de exemplo em `challenge/samples/` exercitam cada limite e caminho de falha

- `orders.channel-a` - 5 eventos incluindo 1 duplicata exata filtrada pela `idempotency`.
- `orders.channel-b` - 6 eventos incluindo 1 evento sem `total_cents` obrigatório, enviado em definitivo para a DLQ pela `ingestion`.
- `orders.channel-c` - 6 eventos exercitando o limite mais restrito de 50000 centavos e a precedência de regras.

Saídas esperadas nos tópicos de destino

- 15 decisões únicas em `analyses.decided` e `analytics.events`
- 7 lançamentos aprovados em `accounting.entries`
- 21 pedidos de envio em `communications.dispatches`
- 1 mensagem morta em `orders.channel-b`

## Prova de Isolamento de Falhas

Executar `python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures` para o `distributor` antes da publicação, comprova que `communication` entrega todos os 21 envios enquanto `accounting.entries` permanece com 0, religa o `distributor` e valida a recuperação completa dos 7 lançamentos contábeis e 15 registros analíticos.
