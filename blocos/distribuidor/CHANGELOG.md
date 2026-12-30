# Mudanças

## 1.0.1

- `dependencias.transporte`, em `/saude`, volta a `ok` na primeira leitura que dá certo. Antes, se a leitura trazia mensagem, seguia `indisponivel` até a confirmação dela. A regra de `estado` não mudou.

## 1.0.0

- Leitura de um tópico e publicação de uma projeção por destino, com mapa declarativo, condição `quando` e `id` determinístico.
- Rejeição com atraso e pausa na falha temporária; rejeição definitiva no evento que não pode ser projetado e na publicação recusada com 400 ou 413.
- Depois de uma falha temporária, leitura de uma mensagem por vez até uma confirmação, para que uma única mensagem ruim não leve as boas do lote para as mortas. Os limites dessa proteção estão no README, em "Como falha".
- Publicação em UTF-8 sem escape de acento, para que a cópia não passe do limite do transporte por causa dele.
- Pausa de até 3600 segundos, no contrato e no código, e porta inválida ou espaço em `transporte.url` recusados ao iniciar.
- Contratos em `contrato/configuracao.schema.json` e `contrato/asyncapi.json`.
