# Especificação - Bloco __TITLE__

## Escopo

O bloco roda como processo independente (`python -m __NAME__`) e é consumido apenas pelos contratos publicados. Ele não compartilha código com outros blocos.

## Contratos

- `contracts/config.schema.json`: a configuração aceita pelo carregador. Campos desconhecidos são rejeitados.
- `contracts/health.openapi.json`: `GET /health` devolve 200 com `block`, `version`, `status` e `ready`. Outros métodos devolvem 405 com `Allow: GET`; os erros usam `application/problem+json` (RFC 9457).

## Limites Operacionais

O esqueleto não guarda estado e não tem dependência. Registre aqui cada limite que a capacidade real trouxer: garantias de entrega, o que fica só em memória e o que um reinício perde.
