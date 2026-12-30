# Regras da análise

O cenário é hipotético, e as regras e os valores foram inventados para o desafio. Elas são um ponto de partida: troque-as pela sua regra quando quiser. A prova de ponta a ponta em `desafio/aceite/` confere estas.

A função `decidir`, em `desafio/esqueleto/produto/decisao.py`, aplica as regras nesta ordem. A primeira que casar decide.

| Ordem | Condição | Decisão | `motivo`, com o texto exato |
| :---- | :---- | :---- | :---- |
| 1 | `valor_centavos` igual a 0 | recusado | `valor zerado` |
| 2 | `valor_centavos` acima de 100000 | recusado | `valor acima do limite` |
| 3 | `canal_origem` igual a `canal-c` e `valor_centavos` acima de 50000 | recusado | `valor acima do limite do canal` |
| 4 | qualquer outro pedido | aceito | `dentro do limite` |

"Acima" exclui o próprio limite: 100000 é aceito em `canal-a` e em `canal-b`, e 50000 é aceito em `canal-c`.

A ordem muda o motivo, e não a decisão. Um pedido de 100001 em `canal-c` casa com as regras 2 e 3 e sai com `valor acima do limite`.

Os valores estão em centavos, como inteiros: 100000 são mil unidades da moeda. O pedido que chega à função já passou pela conferência de formato do servidor, então a regra não precisa tratar campo ausente nem valor negativo.
