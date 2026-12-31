# Referência de Arquitetura v2.0.0

Idioma - [English](../en/architecture.md) | [Português (BR)](architecture.md)

## Princípio Central

Nenhum building block importa código de outro building block nem de biblioteca compartilhada. Toda interação entre blocos ocorre exclusivamente via contratos abertos versionados em tempo de execução. Dentro de cada bloco, uma Arquitetura Hexagonal padronizada governa todas as fronteiras de módulos.

## Blueprint Hexagonal Interno

Todo bloco em `blocks/<name>/` aplica direção estrita de dependência verificada automaticamente pela regra `R11` do `tools/verifier`

- `domain/` - Modelos puros, políticas, especificações, pipelines de transformação, builders de CloudEvents e máquina de estados de resiliência. Zero imports de camadas externas.
- `ports/` - Interfaces `typing.Protocol` definindo contratos de saída como `KeyRepository`, `EventTransportPort`, `DestinationPort`, `IdempotencyPort` e `CatalogRepository`.
- `application/` - Serviços e workers de eventos orquestrando apenas `domain/` e `ports/`. Zero imports de `adapters/`.
- `adapters/inbound/` - Servidores HTTP REST, sondas `/health` e servidor MCP stdio JSON-RPC.
- `adapters/outbound/` - SQLite, memória, clientes HTTP e adaptadores opcionais AWS DynamoDB e SQS/SNS consumindo os módulos Terraform.
- `config/` - Carregamento de configuração alinhado a JSON Schema com defaults seguros e precedência de variáveis de ambiente.
- `bootstrap.py` - Composition Root único conectando adaptadores concretos via Factory.

## Design Patterns Aplicados

- **Ports and Adapters com Composition Root** nos cinco blocos.
- **Repository Pattern** em `idempotency` e `catalog`.
- **Strategy Pattern** para ranking de busca, curvas de backoff e transformadores de campos.
- **Specification Pattern** para predicados `when` compostos em `ingestion`, `distributor` e `communication`.
- **State Machine Explícita** controlando fases `STARTING`, `READY`, `PAUSED` e `RECOVERING_SINGLE`.
- **Builder Pattern** para envelopes CloudEvents 1.0 determinísticos e propagação W3C `traceparent`.
- **Factory Pattern** selecionando adaptadores locais ou AWS somente por configuração.

## Limites Operacionais

- **A entrega é pelo menos uma vez.** Uma mensagem pode chegar a um worker, ao produto ou a um tópico seguinte mais de uma vez. Os ids dos eventos são determinísticos para que a repetição carregue o mesmo id, e todo consumidor precisa deduplicar por ele.
- **A proteção de leitura unitária vive em memória.** Depois de uma falha, o worker lê uma mensagem por vez para que uma mensagem defeituosa não gaste as entregas das vizinhas. Essa marca não é persistida. Depois de um reinício, o worker volta a ler lotes cheios, e as mensagens boas atrás da defeituosa perdem mais uma entrega cada.
- **Um reinício durante a pausa gasta entregas.** As mensagens já reservadas quando a dependência caiu voltam para a fila com a contagem de entregas aumentada. Reinícios suficientes com a dependência fora podem levar mensagens boas para a fila de mensagens mortas sem que tenham sido tratadas.
- **Ler uma mensagem por lote reduz a perda e não a elimina.** A mensagem da frente da fila ainda paga uma entrega por reinício.
- **Mensagens mortas precisam de dono.** Os blocos as contam e expõem no `/health`, e esvaziar ou reenviar é decisão de quem opera.
