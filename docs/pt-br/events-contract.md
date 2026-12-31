# Contrato de Eventos do Desafio

Idioma - [English](../en/events-contract.md) | [Português (BR)](events-contract.md)

Define os payloads canônicos `data` pertencentes ao produto do desafio. Os building blocks nunca fixam esses campos de negócio no código e os referenciam apenas por caminhos declarativos.

## 1. `example.analysis.requested.v1`

Esquema formal - [example.analysis.requested.v1.schema.json](../en/events/example.analysis.requested.v1.schema.json).

| Campo | Tipo | Significado |
| --- | --- | --- |
| `order_id` | string | Identificador do pedido na origem mapeado para `subject` |
| `amount_cents` | inteiro >= 0 | Valor do pedido em centavos |
| `origin_channel` | string | Canal de origem como `channel-a`, `channel-b` ou `channel-c` |
| `contact.email` | string ou null | E-mail do solicitante |
| `contact.phone` | string ou null | Telefone do solicitante |
| `contact.device_id` | string ou null, opcional | Identificador do dispositivo usado por canais de push |

## 2. `example.analysis.decided.v1`

Esquema formal - [example.analysis.decided.v1.schema.json](../en/events/example.analysis.decided.v1.schema.json).

Carrega todos os campos de `example.analysis.requested.v1` somados a

- `decision` - `approved` ou `rejected`
- `reason` - texto de 1 a 200 caracteres explicando o motivo sem dados pessoais

## 3. Eventos Derivados

- `example.accounting.entry.requested.v1` - Publicado pelo `distributor` em `accounting.entries` somente quando `$.decision == "approved"`. Esquema formal - [example.accounting.entry.requested.v1.schema.json](../en/events/example.accounting.entry.requested.v1.schema.json).
- `example.analysis.recorded.v1` - Publicado pelo `distributor` em `analytics.events` para toda decisão, sem dados pessoais. `reason` vale `null` quando o evento decidido não traz motivo, porque o mapeamento declara `"$default": null`. Esquema formal - [example.analysis.recorded.v1.schema.json](../en/events/example.analysis.recorded.v1.schema.json).
- `example.communication.requested.v1` - Publicado pelo `communication` em `communications.dispatches` uma vez por canal correspondente com destinatário presente. `subject` existe apenas em canais de formato `subject_and_body`, e `metadata`, apenas quando o canal a declara. Esquema formal - [example.communication.requested.v1.schema.json](../en/events/example.communication.requested.v1.schema.json).

## 4. Extensões CloudEvents

Os esquemas acima descrevem apenas `data`. Os blocos acrescentam ao envelope os atributos de extensão abaixo, todos em minúsculas, como exige o CloudEvents 1.0.

| Extensão | Tipo | Definida por | Significado |
| --- | --- | --- | --- |
| `correlationid` | string | todos os blocos | Copiada do evento de origem ou derivada de forma determinística de `source` e `id` |
| `traceparent` | string | todos os blocos | Valor do W3C Trace Context continuado a partir do evento de origem |
| `sourcetopic` | string | todos os blocos | Tópico de onde o evento de origem foi lido |
| `sourceid` | string | todos os blocos | `id` do evento de origem |
| `receivedat` | string, RFC 3339 | `ingestion` | Instante em que o bloco leu o evento de origem |
| `deliveries` | inteiro | `ingestion` | Número da tentativa de entrega do evento de origem naquela leitura |
| `dedupverified` | booleano, opcional | `ingestion` | `false` quando a checagem de idempotência não pôde ser confirmada, ausente nos demais casos; os blocos seguintes a copiam |
