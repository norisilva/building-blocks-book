# Guia de Personalização

Idioma - [English](../en/customization-guide.md) | [Português (BR)](customization-guide.md)

Todo building block segue o princípio Opinativo por Padrão e Extensível por Design em três camadas progressivas.

## Camada 1 - Configuração de Aplicação

- `idempotency` - Configure `storage.backend`, `key_policy`, `ttl_policy`, `http` e `observability` via `contracts/config.schema.json`.
- `catalog` - Configure `roots`, `search.strategy`, `search.field_weights`, `reload.mode` e o cache de `mcp`.
- `ingestion` - Utilize pipelines `$transforms`, `$coalesce`, `$concat`, filtros `when` por entrada, overrides de leitura e visibilidade por tópico, `headers` customizados para o destino e chave de negócio via `idempotency.key_path`.
- `distributor` - Utilize múltiplas `sources`, predicados `when` compostos, transformações no mapper, políticas `on_missing_field` e roteamento dinâmico com `topic_template` e `allowed_topics`.
- `communication` - Declare quaisquer `channels` com caminho de destinatário, formato, limite de tamanho e metadados, escolha `first_match` ou `all_matches` e aplique filtros de template como `upper`, `lower`, `currency_cents`, `default` e `truncate`.

## Camada 2 - Módulos Terraform com Profiles e Overrides

Os quatro módulos de infraestrutura em `blocks/*/terraform/` aceitam `profile = "dev" | "standard" | "production"` somado a sobrescrita granular de variáveis

- `idempotency/terraform` - Variáveis cobrindo modo de cobrança, capacidade provisionada, TTL, PITR, proteção contra deleção, criptografia KMS, classe de tabela, streams, toggles IAM, alarmes e tags.
- `ingestion/terraform` - Mapa de objetos por tópico suportando visibilidade, limite de entregas, retenção, long polling, delay, toggle de DLQ, filtros SNS, KMS ou SQS SSE, política IAM de publicação, alarmes e tags.
- `distributor/terraform` e `communication/terraform` - Fila SQS de assinatura, DLQ, assinatura SNS com filtro, política IAM de leitura e publicação, criptografia, alarmes e tags.

## Camada 3 - Adaptadores Plugáveis de Saída

Alterne `storage.backend = "dynamodb"` em `idempotency` ou `transport.backend = "aws_sqs_sns"` nos blocos orientados a eventos para conectar diretamente aos recursos provisionados pelos módulos Terraform sem alterar código de domínio.

A lista oficial de entradas de cada módulo é o seu `variables.tf`. Filas FIFO não são suportadas por estes módulos.
