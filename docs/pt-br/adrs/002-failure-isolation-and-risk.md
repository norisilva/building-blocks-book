# ADR-002 Isolamento de Falhas e Risco

Idioma - [English](../../en/adrs/002-failure-isolation-and-risk.md) | [Português (BR)](002-failure-isolation-and-risk.md)

## Status

Aceito

## Contexto

Capacidades compartilhadas em tempo de execução concentram raio de impacto operacional. Consumidores precisam de garantias explícitas sobre como cada bloco falha e como proteger seus fluxos de domínio.

## Decisão

- Cada bloco declara `failure_modes` no `block.json` e na documentação, detalhando modos de falha, fronteiras de isolamento e comportamento exigido do consumidor.
- Todo processo expõe `GET /health` com estado estruturado `ok`, `degraded` ou `unavailable`, indicador de prontidão, estado das dependências e contadores.
- Blocos orientados a eventos implementam uma máquina de estados explícita de resiliência cobrindo `STARTING`, `READY`, `PAUSED` e `RECOVERING_SINGLE` para evitar que mensagens defeituosas ou paradas de dependência esgotem retentativas de lotes saudáveis.
- Erros HTTP seguem o padrão RFC 9457 `application/problem+json` com identificadores URN determinísticos.

## Consequências

- O comportamento em cenários de falha se torna testável, previsível e visível para pessoas e agentes de IA pelo catálogo.
