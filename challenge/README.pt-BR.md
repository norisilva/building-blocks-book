# Desafio do Produto

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

Construa um novo produto de análise de pedidos escrevendo apenas a função de regra de negócio `decide` em `challenge/skeleton/product/decision.py`. Toda ingestão, deduplicação, distribuição, comunicação multicanal e descoberta ficam nos building blocks.

## Etapas

1. Consulte o catálogo com `python -m bb discover --query "deduplication"` em inglês ou `python -m bb discover --query "duplicidade" --locale pt-BR` em português.
2. Leia as regras em [RULES.pt-BR.md](RULES.pt-BR.md).
3. Implemente `decide` em `challenge/skeleton/product/decision.py`.
4. Execute o teste de aceite ponta a ponta

```bash
python challenge/acceptance --with-failures
```

Compare com a solução de referência

```bash
python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures
```

## O que o Aceite Confere

O teste de aceite deriva cada resultado esperado de [RULES.pt-BR.md](RULES.pt-BR.md) e compara conteúdo, não contagens. Ele confere o `(order_id, decision, reason)` exato de cada registro analítico, a referência e o valor exatos de cada lançamento contábil, o `(order_id, channel, template)` exato de cada envio e o id de cada mensagem na fila de mensagens mortas.

Além dos arquivos em `challenge/samples`, o teste publica pedidos de fronteira ocultos, gerados por ele mesmo, com valores dos dois lados de cada limite das regras e valores longe dos limites, até dez vezes cada um. Uma solução escrita só para casar com as amostras não passa.

Antes do fluxo, o teste pergunta ao produto, de forma direta, sobre os mesmos valores e sobre mais alguns sorteados naquela execução, um dentro de cada faixa entre os limites para cada canal. A semente do sorteio aparece na saída, também quando um valor sorteado falha. Para repetir uma execução, passe a semente com `--seed` ou defina `CHALLENGE_PROBE_SEED`. As regras não definem valor negativo, e o produto recusa um como pedido inválido, então o teste não envia nenhum.

Uma solução correta imprime estes totais, que o teste calcula a partir dos eventos publicados

```text
ok - complete flow verified (39 in, 37 decided, 16 accounting, 37 analytics, 65 dispatches, 1 DLQ)
```

As 39 mensagens geram 37 decisões porque um pedido é entregue duas vezes e uma mensagem é inválida e termina na fila de mensagens mortas. Com `--with-failures`, o teste também para o distribuidor, publica tudo e exige os mesmos resultados depois do reinício.

O comando termina com 0 no sucesso, com 1 quando o produto dá um resultado errado e com 2 em erro de uso, como um caminho inexistente. As falhas saem em uma linha, sem traceback.

## Premissas de Tempo

Estes valores vêm de `challenge/skeleton/config` e do próprio teste. Uma solução que os ignora falha mesmo com a regra certa.

- A ingestão espera `5` s pela resposta do produto a cada pedido. Uma resposta mais lenta conta como falha e a mensagem é entregue de novo.
- Uma mensagem não confirmada volta para a fila depois de `30` s e, depois de `5` entregas, vai para a fila de mensagens mortas.
- O teste espera até `20` s pelas mensagens esperadas de cada tópico de saída.
- O produto atende requisições de forma concorrente, uma thread por requisição, então `decide` pode rodar para vários pedidos ao mesmo tempo. Mantenha a função pura, sem estado mutável compartilhado, esperas ou chamadas de rede.
- A entrega é pelo menos uma vez. O bloco de idempotência garante uma decisão por pedido, desde que `decide` devolva a mesma resposta para o mesmo pedido.
