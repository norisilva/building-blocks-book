# Contrato de Transporte de Eventos v2.0.0

Idioma - [English](../en/transport-contract.md) | [Português (BR)](transport-contract.md)

Este contrato define como blocos orientados a eventos trocam mensagens CloudEvents 1.0 sem acoplamento a um broker específico. O desenvolvimento local usa `tools/local-transport` enquanto o modo cloud conecta via `AwsSqsSnsTransport`.

Especificação OpenAPI formal - [tools/local-transport/contracts/openapi.json](../../tools/local-transport/contracts/openapi.json).

## Semântica Principal

- **Tópico** - Fluxo nomeado seguindo `^[a-z0-9][a-z0-9.-]{0,62}$`, criado na primeira publicação ou assinatura.
- **Mensagem** - Envelope JSON CloudEvents 1.0 de até 256 KiB com atributos obrigatórios `specversion`, `id`, `source` e `type`.
- **Assinatura** - Grupo de consumo nomeado por tópico. Cada assinatura recebe uma cópia dos eventos publicados após sua criação.
- **Garantia de Entrega** - Entrega de ao menos uma vez com prazo de visibilidade e envio para DLQ ao esgotar `max_deliveries`.

## Operações HTTP

| Operação | Rota | Status de Sucesso |
| --- | --- | --- |
| Publicar evento | `POST /v1/topics/{topic}/messages` | 202 |
| Criar ou atualizar assinatura | `PUT /v1/topics/{topic}/subscriptions/{subscription}` | 201 ou 200 |
| Ler lote com visibilidade | `POST /v1/topics/{topic}/subscriptions/{subscription}/reads` | 200 |
| Confirmar recibos | `POST /v1/topics/{topic}/subscriptions/{subscription}/acks` | 200 |
| Rejeitar com atraso ou definitivo para DLQ | `POST /v1/topics/{topic}/subscriptions/{subscription}/nacks` | 200 |
| Estender a reserva de recibos sem contar entrega | `POST /v1/topics/{topic}/subscriptions/{subscription}/extensions` | 200 |
| Listar mensagens mortas | `GET /v1/topics/{topic}/subscriptions/{subscription}/dlq` | 200 |
| Reenviar mensagem morta | `POST /v1/topics/{topic}/subscriptions/{subscription}/dlq/{position}/requeue` | 204 |
| Diagnóstico e saúde | `GET /v1/topics` e `GET /health` | 200 |

## Prontidão e Proteção Contra Ausência de Assinante

1. Consumidores criam suas assinaturas antes de reportar `ready = true` em `/health`.
2. Orquestradores iniciam consumidores antes de produtores em cada tópico.
3. Publicadores verificam o campo `subscriptions` e rejeitam temporariamente ou seguem conforme `on_no_subscriber`.

## Erros

Toda resposta de erro é um documento de problema da RFC 9457, com tipo de mídia `application/problem+json` e um URN estável em `type`. Cada `type` corresponde a um único status HTTP.

| Status | Quando |
| --- | --- |
| 400 | JSON malformado, envelope CloudEvents inválido, nome de tópico ou de assinatura inválido, corpo da requisição não recebido dentro do prazo total |
| 404 | Rota, tópico, assinatura ou posição de mensagem morta desconhecidos |
| 405 | Método não suportado pela rota; a resposta traz `Allow` |
| 413 | Mensagem maior que 262144 bytes, contados no corpo codificado em UTF-8 |
| 503 | Armazenamento indisponível; o cliente pode tentar de novo |

Um recibo vencido ou desconhecido em `acks`, `nacks` ou `extensions` não é erro. A resposta é 200: `acks` e `nacks` informam quantos recibos foram aplicados, e `extensions` lista em `expired` os recibos que não estão mais reservados.
