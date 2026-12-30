# Mudanças

## 1.0.2

- `dependencias.transporte`, em `/saude`, volta a `ok` na primeira leitura que dá certo, mesmo com a fila vazia. Antes, depois de uma publicação recusada com 503, seguia `indisponivel` até a próxima confirmação. A regra de `estado` não mudou.
- Devolução de mensagens recusada pelo transporte também deixa a dependência `indisponivel`.

## 1.0.1

- `dependencias.transporte`, em `/saude`, usa só `ok` e `indisponivel`, como nos outros blocos. Antes saía `degradado`, até quando a causa era a saída sem assinante, com o transporte de pé.

## 1.0.0

- Leitura de um tópico, escolha do modelo por regra e publicação de um pedido de envio por canal: SMS, WhatsApp e e-mail.
- Modelos versionados, conferidos ao iniciar.
- Pausa com intervalo crescente em falha temporária e rejeição definitiva em erro de preenchimento.
- Leitura de uma mensagem por vez depois de falha temporária, até a próxima confirmação, para que uma mensagem ruim não leve as outras para as mortas. Os limites dessa proteção estão no README, em "Limites da pausa".
- Endereço de transporte inválido e pausa acima de 3600 segundos encerram com código 2.
- Contratos em `contrato/asyncapi.json` e `contrato/configuracao.schema.json`.
