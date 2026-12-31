# Building Block Distributor

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Propósito e Fronteira

Consome eventos de um ou mais tópicos de origem, avalia predicados Specification compostos, projeta payloads sem dados pessoais com pipelines de transformação e distribui para N tópicos estáticos ou dinâmicos com lista de permitidos.

## Golden Path em 60 Segundos

```bash
cd blocks/distributor
python -m distributor --config examples/minimal.config.json
```

O worker responde `GET /health` em `127.0.0.1:8130`. Só o HTTP 200 significa pronto.

## Níveis de Personalização

| Nível | Foco | Exemplos de Configuração |
| --- | --- | --- |
| Básico | Padrões do Golden Path | `source` único, `targets` estáticos, pausa exponencial segura |
| Intermediário | Regras e projeções | `when` composto via Specification, `$transforms`, múltiplas `sources`, `on_missing_field`, `topic_template` com `allowed_topics` |
| Avançado | Transporte em nuvem e IaC | `transport.backend = "aws_sqs_sns"` integrado ao [terraform/main.tf](terraform/main.tf) `profile = "production"` |

Um destino tem um `topic` fixo ou um `topic_template` com `allowed_topics`, nunca os dois. Um tópico de destino não pode ser um tópico de origem. Chaves desconhecidas são rejeitadas em todos os níveis da configuração.

### Variáveis de Ambiente

| Variável | Efeito |
| --- | --- |
| `DISTRIBUTOR_CONFIG` | Caminho do arquivo de configuração quando `--config` não é informado |
| `DISTRIBUTOR_HOST` | Host do servidor de saúde, padrão `127.0.0.1` |
| `DISTRIBUTOR_PORT` | Porta do servidor de saúde, padrão `8130` |
| `DISTRIBUTOR_TRANSPORT_BACKEND` | Substitui `transport.backend` (`http` ou `aws_sqs_sns`) |
| `TRANSPORT_URL` | Substitui `transport.url` do backend `http` |
| `AWS_REGION` | Substitui `transport.aws_region` |
| `AWS_ENDPOINT_URL` | Substitui `transport.aws_endpoint_url` |

### Transporte AWS

O backend `aws_sqs_sns` precisa da dependência opcional `boto3`; sem ela, o bloco falha na partida com erro de configuração.

| Ajuste | Significado |
| --- | --- |
| `transport.queue_urls` | URL da fila SQS de cada tópico de origem, obrigatória |
| `transport.dlq_urls` | URL da fila de mensagens mortas de cada tópico de origem, obrigatória; a rejeição permanente copia para lá o corpo sem alteração, com o atributo `rejectionreason`, e apaga a mensagem |
| `transport.topic_arns` | ARN do tópico SNS de cada tópico de destino fixo ou permitido |
| `transport.local_emulator` | Booleano, padrão `false`; só `true` habilita credenciais fictícias para um emulador local. `AWS_ENDPOINT_URL` sozinha nunca habilita |
| `polling.max_messages` | No máximo 10 com este backend |

### Módulo Terraform

O módulo em [terraform/](terraform/) cria a fila da assinatura, o caminho de mensagens mortas e a política IAM. A saída `block_transport_config` tem o formato da seção `transport`, com `queue_urls`, `dlq_urls` e `topic_arns`.

| Entrada | Regra |
| --- | --- |
| `name_prefix` | Conjunto restrito de caracteres; o nome composto da fila precisa caber nos 80 caracteres do SQS |
| `source_topic_arn`, `target_topic_arns` | ARNs completos de tópico SNS, sem curinga e sem `.fifo` |
| `create_dlq` | Com `false`, `dead_letter_target_arn` é obrigatória, e assim a fila sempre tem um caminho de mensagens mortas |
| `dead_letter_target_arn` | ARN de uma fila SQS de mensagens mortas já existente; a política do bloco concede `sqs:SendMessage` nela |
| `dlq_retention_seconds` | Não pode ser menor que a retenção da fila principal |
| `alarm_actions` | Obrigatória quando os alarmes estão ligados, o que o perfil `production` faz por padrão |
| `kms_master_key_id` | ARN de uma chave KMS, apelidos são rejeitados; a criptografia gerenciada pelo SQS fica sem valor definido |
| `runtime_topic_names` | Mapeia um nome de tópico SNS para o nome de tópico usado na configuração de execução; um nome de execução representa uma fila e um ARN de tópico, e dois tópicos mapeados para o mesmo nome são rejeitados |

O perfil `dev` mantém o padrão do provedor para a criptografia da fila.

## Quando Usar e Quando Sair do Golden Path

- Use para remover dados pessoais e distribuir fatos de domínio para contabilidade, analítico, auditoria ou tópicos regionais.
- Saia quando o envio exigir templates por canal e busca de destinatário, papel do bloco `communication`.

## Contratos

- Eventos AsyncAPI - [contracts/asyncapi.json](contracts/asyncapi.json)
- OpenAPI da sonda de saúde - [contracts/health.openapi.json](contracts/health.openapi.json)
- Esquema de configuração - [contracts/config.schema.json](contracts/config.schema.json)
- O esquema não expressa todas as regras: o loader também recusa nomes de destino duplicados, um destino que publica em um tópico de origem, `resilience.initial_pause_seconds` acima de `resilience.max_pause_seconds`, entradas AWS ausentes por tópico e uma expressão regular de `when` acima do orçamento de custo. A lista completa está em [SPEC.pt-BR.md](SPEC.pt-BR.md).
- A configuração é entrada confiável. A checagem de expressão regular é um orçamento estático conservador de custo contra padrões catastróficos acidentais, e não uma garantia contra todo padrão. São recusados: comentários embutidos `(?#...)`, a flag verbosa `(?x)`, referências retroativas, grupos condicionais, lookahead e lookbehind, um `*`, `+`, `?` ou `{m,n}` aplicado a um grupo, uma repetição de um corpo que pode casar com a cadeia vazia, grupos aninhados em mais de 8 níveis, e todo padrão cujo custo estimado passa do orçamento de 2000000, no qual nenhum `*`, `+` ou `{n,}` sem limite cabe. Padrões comuns recusados e a reescrita de cada um: `error.*timeout` vira `^.{0,100}error.{0,40}timeout`; `^[a-z]+-[0-9]+$` vira `^[a-z]{1,32}-[0-9]{1,12}$`; `(\w+\s?)+$` vira `^[\w\s]{1,200}$`. A regra prática é ancorar o padrão e limitar cada quantificador. O padrão aceito mais lento medido levou cerca de 0.035 s em um valor de 4096 caracteres: o pior caso encontrado por busca dirigida e fuzzing, não um máximo provado.

## Modos de Falha e Recuperação

- Campos ausentes acionam `dead_letter`, `skip_target` ou `use_null` conforme o `on_missing_field` do destino.
- A mensagem que não pode ser projetada, serializada ou publicada dentro de 262144 bytes é rejeitada sozinha; nada dela é publicado e o resto do lote continua.
- Um erro transitório de transporte pausa só a origem que falhou, com recuo exponencial; as outras origens seguem. Depois da pausa, a origem é lida uma mensagem por vez até se recuperar.
- A rejeição de conteúdo pelo broker é permanente: a mensagem vai para o caminho de mensagens mortas, sem pausa.
- Um erro de configuração do transporte, como acesso negado ou fila inexistente, é registrado no nível `error` e mantém a origem pausada.
- `/health` responde HTTP 503 com status `unavailable` até que todas as origens estejam assinadas e sempre que o transporte de uma origem falha. Responde HTTP 200 com `ok`, ou com `degraded` durante uma pausa ou a recuperação de leitura única.
- Ao receber SIGTERM, o worker para de ler, interrompe a pausa e fecha o servidor de saúde.

## Checklist de Prontidão para Produção

- Provisione fila SQS, DLQ, assinatura SNS e política IAM de publicação com Terraform `profile = "production"`.
- Copie `block_transport_config` para a seção `transport` e mantenha `transport.local_emulator` em `false`.
- Defina sempre `allowed_topics` ao habilitar `topic_template`.
- Torne idempotente pelo `id` do evento todo consumidor dos tópicos de destino: a entrega é pelo menos uma vez.
