# Local Transport

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

Ferramenta de desenvolvimento que implementa o Contrato HTTP de Transporte de Eventos v2 sobre SQLite, usando apenas a biblioteca padrão do Python. Ela faz o papel de um broker gerenciado na máquina de quem desenvolve. Não foi feita para produção.

## Início Rápido

```bash
cd tools/local-transport
python -m local_transport
```

O processo registra uma linha JSON com `listening` e a porta em uso. Ele termina com código `2` quando a configuração ou o armazenamento é inválido e com código `3` quando a porta está ocupada. `Ctrl+C`, `SIGTERM` e, no Windows, `Ctrl+Break` (`SIGBREAK`) o encerram do mesmo jeito: o laço de atendimento termina, o socket de escuta e o armazenamento são fechados e o código de saída é `0`. No Windows, um encerramento forçado não entrega `SIGTERM`, então nada se perde, mas nada é fechado.

## Variáveis de Ambiente

| Variável | Padrão | Significado |
| --- | --- | --- |
| `TRANSPORT_HOST` | `127.0.0.1` | Endereço de escuta. |
| `TRANSPORT_PORT` | `8090` | Porta de escuta, de `0` a `65535`, escrita só com dígitos ASCII; `0` pede uma porta livre ao sistema. Qualquer outra coisa registra uma linha de erro e termina com código `2`. |
| `TRANSPORT_DATA` | `local-data` | Pasta que guarda o `transport.sqlite`. |

## Rotas

| Rota | Finalidade |
| --- | --- |
| `GET /health` | Prontidão, estado do armazenamento e contadores. |
| `GET /v1/topics` | Tópicos, assinaturas e as contagens de pendentes, em processamento e mortas. |
| `POST /v1/topics/{topic}/messages` | Publica um envelope CloudEvents 1.0. |
| `PUT /v1/topics/{topic}/subscriptions/{subscription}` | Cria ou atualiza uma assinatura. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/reads` | Lê mensagens, com long polling opcional. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/acks` | Confirma mensagens pelo recibo. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/nacks` | Devolve mensagens, ou as rejeita em definitivo com `permanent`. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/extensions` | Estende o prazo de mensagens ainda em processamento, sem gastar uma entrega. |
| `GET /v1/topics/{topic}/subscriptions/{subscription}/dlq` | Lista as mensagens mortas. |
| `POST /v1/topics/{topic}/subscriptions/{subscription}/dlq/{position}/requeue` | Devolve uma mensagem morta à fila. |

Uma rota conhecida chamada com outro método responde 405 com o cabeçalho `Allow`. Uma rota desconhecida responde 404 para qualquer método.

## Limites e Validação

- O corpo de uma requisição pode ter no máximo 262144 bytes (256 KiB), contados em bytes do texto UTF-8 e não em caracteres. Um byte a mais responde 413. A resposta sai só com o cabeçalho `Content-Length`, sem esperar o corpo, e a conexão é fechada.
- O corpo inteiro precisa chegar em até 10 s. Um corpo que chega em gotas e perde esse prazo responde 400, e a conexão é fechada.
- Um evento publicado precisa trazer `specversion`, `id`, `source` e `type`. Todo nome de atributo, exceto `data` e `data_base64`, precisa casar com `[a-z0-9]{1,20}`. `time` e `receivedat` precisam ser datas RFC 3339, `deliveries` um inteiro a partir de 1 e `dedupverified` um booleano. `data` e `data_base64` não podem vir juntos, e `data_base64` precisa ser base64 válido. Cada um desses casos responde 400.
- Uma assinatura aceita apenas `max_deliveries` (de 1 a 100, padrão 5) e `visibility_timeout_seconds` (de 0.1 a 3600, padrão 30). Qualquer outro campo responde 422.
- Uma leitura aceita `max` (de 1 a 100, padrão 10) e `wait_seconds` (de 0 a 20, padrão 0).
- Uma extensão exige `receipts`, uma lista de textos, e `visibility_timeout_seconds`, um número acima de 0 e de até 3600. Campo ausente, tipo errado ou valor fora da faixa responde 422.
- Um corpo vazio em assinatura e em leitura significa os valores padrão. Qualquer valor JSON que não seja um objeto, inclusive `null`, responde 400.

## Erros

Os erros são documentos RFC 9457 servidos como `application/problem+json`. O `type` é `urn:tool:local-transport:error:` seguido do código, e cada código tem um único status HTTP, exceto `invalid-request`, cujo status vem da camada HTTP.

| Código | Status | Quando |
| --- | --- | --- |
| `invalid-request` | 400, 414, 431 ou 505 | Linha de requisição ou bloco de cabeçalhos que a camada HTTP recusa. |
| `malformed-body` | 400 | Corpo ausente, incompleto, que não é JSON ou que não é um objeto. |
| `invalid-event` | 400 | Envelope que quebra as regras de CloudEvents acima. |
| `invalid-name` | 400 | Nome de tópico ou de assinatura fora do formato aceito. |
| `not-found` | 404 | Rota, assinatura ou posição de mensagem morta desconhecida. |
| `method-not-allowed` | 405 | Rota conhecida chamada com outro método. |
| `payload-too-large` | 413 | Corpo acima de 262144 bytes. |
| `invalid-parameter` | 422 | Campo com tipo errado, valor fora da faixa ou campo desconhecido. |
| `internal-error` | 500 | Falha inesperada. |
| `storage-unavailable` | 503 | O arquivo SQLite permaneceu travado ou ilegível. |

## Armazenamento e Saúde

- Todo o estado fica no arquivo SQLite, então mensagens pendentes, em processamento e mortas sobrevivem a um reinício. Os contadores do `/health`, inclusive `published`, são calculados a partir do armazenamento.
- Cada chamada espera no máximo 2 s pelo armazenamento, somando a fila interna e uma trava mantida por outro programa. Chamadas concorrentes não somam suas esperas.
- Enquanto o armazenamento está travado, o `/health` responde 503 com um corpo JSON no formato de saúde: `status` vale `unavailable`, `ready` vale `false` e `dependencies.storage` vale `unavailable`. Ele volta a 200 com `dependencies.storage` igual a `ok` quando a trava é liberada.
- Um recibo vencido, ou que pertence a outra assinatura, não é confirmado. A resposta o lista em `unknown`, à parte dos confirmados em `acked`, e a mensagem dele continua na fila. Um recibo repetido na mesma chamada conta uma vez.

## Extensão de Prazo

Um consumidor que precisa de mais tempo do que o prazo de visibilidade concede chama a rota `extensions` com os recibos que ainda detém. O prazo de cada um passa a vencer `visibility_timeout_seconds` depois do momento da chamada, qualquer que fosse o tempo restante, de modo que a mesma rota também encurta um prazo. A contagem de entregas não muda e o recibo continua válido: ainda pode ser confirmado, devolvido ou estendido de novo.

A resposta lista em `extended` os recibos cujo prazo mudou. Um recibo desconhecido, já vencido, já confirmado, de mensagem morta ou de outra assinatura vai para `expired`, e nada muda para ele: um prazo vencido não é reativado, e a mensagem é entregue de novo com uma entrega a mais. Um recibo repetido em uma chamada conta uma vez.

## Contrato

Veja [contracts/openapi.json](contracts/openapi.json), um documento OpenAPI 3.1. A suíte em `tests/` exercita o servidor real e falha quando uma resposta não está declarada ali.
