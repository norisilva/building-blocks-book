# Building Block Ingestion

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Propósito e Fronteira

Roda acoplado a um produto para consumir múltiplos tópicos heterogêneos, transformar payloads em CloudEvents canônicos, carimbar o rastro W3C, aplicar idempotência opcional, chamar o produto por HTTP e publicar as decisões. Não contém regra de negócio do produto.

## Golden Path em 60 Segundos

```bash
cd blocks/ingestion
python -m ingestion --config examples/minimal.config.json
```

O bloco só precisa da biblioteca padrão do Python. `boto3` é dependência opcional, importada apenas quando `transport.backend` é `aws_sqs_sns`.

## Níveis de Personalização

| Nível | Foco | Exemplos de configuração |
| --- | --- | --- |
| Básico | Padrões do Golden Path | `mapping` declarativo, backoff exponencial padrão, transporte HTTP local |
| Intermediário | Transformações e resiliência | `$transforms`, `$coalesce`, `$concat`, filtro `when` (com o operador `regex`), `subject`, `idempotency.key_path`, ajustes por tópico, `destination.headers` |
| Avançado | Transporte em nuvem e IaC | `transport.backend = "aws_sqs_sns"` ligado ao [terraform/main.tf](terraform/main.tf) com `profile = "production"`; veja [examples/aws.config.json](examples/aws.config.json) |

`subject` é um caminho na origem. Quando um campo do mapeamento lê o mesmo caminho, o assunto é o valor transformado desse campo (o primeiro na ordem do documento); caso contrário, é o valor da origem.

## Configuração

O carregador recusa chave desconhecida em qualquer nível e concorda com [contracts/config.schema.json](contracts/config.schema.json).

| Variável de ambiente | Efeito |
| --- | --- |
| `INGESTION_CONFIG` | Caminho do arquivo de configuração quando `--config` não é informado |
| `INGESTION_HOST` | Endereço de escuta do servidor de saúde (padrão `127.0.0.1`) |
| `INGESTION_PORT` | Porta do servidor de saúde (padrão `8110`) |
| `INGESTION_TRANSPORT_BACKEND` | Substitui `transport.backend` (`http` ou `aws_sqs_sns`) |
| `TRANSPORT_URL` | Substitui `transport.url` do transporte HTTP local |
| `AWS_REGION` | Substitui `transport.aws_region` |
| `AWS_ENDPOINT_URL` | Substitui `transport.aws_endpoint_url` |

| Chave AWS | Significado |
| --- | --- |
| `transport.queue_urls` | URL da fila SQS por nome de tópico de entrada (obrigatória para toda entrada) |
| `transport.dlq_urls` | URL da fila de mensagens mortas por nome de tópico de entrada (obrigatória para toda entrada); a rejeição permanente envia para lá o corpo sem alteração, com o atributo `rejectionreason`, e depois apaga a mensagem |
| `transport.topic_arns` | ARN do tópico SNS por nome de tópico de saída (obrigatório para `output.topic`) |
| `transport.local_emulator` | Booleano, padrão `false`. Só com `true` o adaptador usa credenciais fixas de emulador; uma URL de endpoint sozinha nunca faz isso |

A saída `block_transport_config` do Terraform tem esse formato. A entrada `runtime_topic_names` mapeia um nome de tópico SNS para o nome de tópico de execução; um nome de execução representa uma fila e um ARN de tópico, e por isso uma segunda fila filtrada no mesmo tópico SNS vai em outra instância do módulo. Na AWS, `polling.max_messages` vai até 10 e a leitura é long polling de `polling.wait_seconds` arredondado para cima, entre 1 e 20 segundos. Mensagem acima de 262144 bytes é recusada antes de publicar.

## Quando Usar e Quando Sair do Golden Path

- Use quando um produto consome vários formatos de entrada e precisa de deduplicação e isolamento padronizados.
- Saia quando não houver chamada síncrona ao produto e bastar o roteamento em leque.

## Contratos

- Eventos AsyncAPI - [contracts/asyncapi.json](contracts/asyncapi.json)
- OpenAPI do destino - [contracts/destination.openapi.json](contracts/destination.openapi.json)
- OpenAPI de saúde - [contracts/health.openapi.json](contracts/health.openapi.json)
- Esquema de configuração - [contracts/config.schema.json](contracts/config.schema.json)

## Modos de Falha e Recuperação

- Erro de mapeamento, HTTP 422 do produto, corpo de mensagem inválido, saída que o broker recusa pelo conteúdo ou erro inesperado em uma mensagem enviam só essa mensagem para a fila de mensagens mortas; o resto do lote continua.
- Indisponibilidade do produto ou da idempotência leva a máquina de estados a `paused`. O worker retém a mensagem que falhou: estende a reserva daquele recibo sem contar entrega, espera a pausa e a sonda de `/health` e tenta de novo a mesma mensagem até que ela seja confirmada ou rejeitada por causa permanente. O restante do lote volta para a fila. Quando a reserva não pode ser estendida, a mensagem também volta para a fila e o worker retoma em `recovering_single`, lendo uma mensagem por vez até confirmar uma. Enquanto uma mensagem está retida, o worker não processa mais nada; os limites estão no [SPEC.pt-BR.md](SPEC.pt-BR.md).
- `/health` responde 503 com `unavailable` até que toda entrada esteja assinada e enquanto o transporte ou o destino estiver fora; 200 com `ok` ou `degraded` nos demais casos. O produto não deve esperar por essa sonda se é por ele que a sonda espera.
- A entrega é pelo menos uma vez. Os limites operacionais estão no [SPEC.pt-BR.md](SPEC.pt-BR.md).
- Uma regex de `when` só carrega quando uma estimativa estática do custo de casamento cabe em um orçamento; é um orçamento para configuração confiável, não uma garantia. O padrão aceito mais lento encontrado por busca dirigida e fuzzing levou 0,33 s em um valor de 4096 caracteres, o que não é um máximo provado. As regras e as reescritas estão no [SPEC.pt-BR.md](SPEC.pt-BR.md).

## Checklist de Prontidão para Produção

- Provisione filas SQS, DLQs, assinaturas SNS e políticas IAM com o Terraform em `profile = "production"`.
- Mantenha `destination.timeout_seconds` abaixo de todo tempo de visibilidade, inclusive os ajustados por entrada.
- Configure `idempotency.key_path` quando a deduplicação por chave de negócio for preferível ao ID do envelope.
- Torne o produto e os consumidores do tópico de saída idempotentes pelo `id` do evento.
