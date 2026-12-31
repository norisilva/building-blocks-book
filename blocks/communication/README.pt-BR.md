# Building Block Communication

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Propósito e Fronteira

Consome eventos de domínio, avalia regras Specification compostas, renderiza modelos versionados com filtros seguros em canais definidos pelo consumidor e publica pedidos de envio. Não guarda credenciais nem envia mensagens externas diretamente.

## Golden Path em 60 Segundos

```bash
cd blocks/communication
python -m communication --config examples/minimal.config.json
```

## Níveis de Personalização

| Nível | Foco | Exemplos de Configuração |
| --- | --- | --- |
| Básico | Padrões do Golden Path | Canais email, SMS e WhatsApp, `first_match`, pausa exponencial segura |
| Intermediário | Canais dinâmicos e filtros | Canais próprios como `push`, `slack`, `webhook`, `max_length` (até 100000) e `metadata` por canal, filtros `upper`, `currency_cents`, `default`, `truncate`, `match_strategy = "all_matches"`, `output.on_no_subscriber` |
| Avançado | Transporte em nuvem e IaC | `transport.backend = "aws_sqs_sns"` com `transport.queue_urls`, `transport.dlq_urls`, `transport.topic_arns`, integrado ao [terraform/main.tf](terraform/main.tf) `profile = "production"` |

## Regras de Configuração

- Chaves desconhecidas são rejeitadas em todos os níveis, e campos booleanos aceitam apenas `true` ou `false`. O carregador e o [contracts/config.schema.json](contracts/config.schema.json) dão o mesmo veredito.
- `templates_dir` precisa ficar dentro da pasta do arquivo de configuração. Defina `allow_external_templates_dir` como `true` para aceitar um caminho absoluto ou um caminho que saia dessa pasta.
- Uma regra `when` aninha até 16 níveis. O operador `regex` aceita padrões de até 256 caracteres, e um valor com mais de 4096 caracteres não casa. O loader também aplica a cada padrão um orçamento estático e conservador de custo. Ele protege a configuração escrita pelo operador, que é entrada confiável, de um padrão catastrófico acidental. Não é garantia contra todo padrão nem de limite de tempo. A verificação percorre o padrão já analisado e calcula inícios vezes escolhas vezes comprimento em um valor de 4096 caracteres: inícios vale 1 quando o padrão começa com `^` ou `\A` (sem a flag multilinha) e 4096 nos outros casos; escolhas multiplica a faixa de cada quantificador variável e o número de alternativas de cada alternância; comprimento conta os passos que o padrão pode dar: um para cada caractere que ele pode consumir, um para cada entrada em grupo de captura ou atômico e um para cada iteração de uma repetição de qualquer coisa que não seja um caractere. Padrão acima de 2000000 é recusado. O padrão aceito mais lento que foi medido levou cerca de 0,04 s em um valor de 4096 caracteres (Python 3.11 e 3.15, na máquina de desenvolvimento). Esse é o pior caso encontrado por busca dirigida e fuzzing, não um máximo provado. Recusados de saída: comentários embutidos (`(?#...)`), modo verboso (`(?x)`), retrorreferências, grupos condicionais, lookahead e lookbehind, e repetição variável (`*`, `+`, `?`, `{m,n}`, `{n,}`) de qualquer coisa que não seja um caractere ou uma classe de caracteres, repetição de algo que pode casar com a string vazia (como `(?:\b){3}` ou `(a?){3}`) e grupos aninhados em mais de 8 níveis. Uma repetição fixa como `{3}` pode envolver um grupo. Na prática, um quantificador sem limite (`*`, `+`, `{n,}`) não cabe, nem em padrão ancorado; um limitado, como `{1,64}`, cabe em qualquer lugar, e um padrão ancorado aceita um de até cerca de `{0,1400}`. Padrões comuns que são recusados, cada um com a reescrita que carrega: `.*error.*` vira `error`; `^\d+(\.\d+)?$` vira `^\d{1,12}(\.\d{1,6}|)$`; `[a-z]+@example\.com` vira `^[a-z]{1,64}@example\.com$`; `^order-.*$` vira `^order-.{0,400}$`. A mensagem de erro diz o motivo e a reescrita.
- O schema em `contracts/config.schema.json` não consegue expressar algumas regras que o loader aplica, então um arquivo que passa no schema ainda pode ser recusado na subida: `output.topic` é diferente de `source.topic`; `initial_pause_seconds` não fica acima de `max_pause_seconds`; todo nome em `rules[].channels` está declarado em `channels`; `templates_dir` resolve dentro da pasta do arquivo de configuração, a não ser que `allow_external_templates_dir` seja `true`; o backend `aws_sqs_sns` precisa de `queue_urls` e `dlq_urls` para `source.topic` e de `topic_arns` para `output.topic`; o orçamento de `regex` acima.
- `aws_sqs_sns` exige `transport.queue_urls` e `transport.dlq_urls` para o tópico de origem e `transport.topic_arns` para o tópico de saída. A saída `block_transport_config` do Terraform tem esse formato.
- `transport.local_emulator` como `true` habilita credenciais fictícias para um emulador local. O padrão é `false`, e uma URL de endpoint sozinha nunca implica credenciais.
- Entradas do Terraform: `kms_master_key_id` aceita apenas o ARN de uma chave KMS, `create_dlq = false` exige `dead_letter_target_arn`, e `alarm_actions` é obrigatório quando os alarmes estão ligados.

## Variáveis de Ambiente

| Variável | Efeito |
| --- | --- |
| `COMMUNICATION_CONFIG` | Caminho do arquivo de configuração quando `--config` não é informado |
| `COMMUNICATION_HOST` | Host do servidor de saúde |
| `COMMUNICATION_PORT` | Porta do servidor de saúde |
| `COMMUNICATION_TRANSPORT_BACKEND` | Substitui `transport.backend` |
| `TRANSPORT_URL` | Substitui a URL do transporte HTTP local |
| `AWS_REGION` | Substitui `transport.aws_region` |
| `AWS_ENDPOINT_URL` | Substitui `transport.aws_endpoint_url` |

## Quando Usar e Quando Sair do Golden Path

- Use para desacoplar texto de notificações, limites de canal e regras de seleção do código de negócio.
- Saia quando for necessário chat interativo em tempo real ou confirmação síncrona de entrega por provedor externo.

## Contratos

- Eventos AsyncAPI 3.0, envelope CloudEvents 1.0 com suas extensões - [contracts/asyncapi.json](contracts/asyncapi.json)
- JSON Schema de configuração - [contracts/config.schema.json](contracts/config.schema.json)
- OpenAPI 3.1 de saúde - [contracts/health.openapi.json](contracts/health.openapi.json)

## Modos de Falha e Recuperação

- Destinatário ausente pula apenas aquele canal.
- Variável ausente ou estouro de tamanho segue `on_missing_variable` com `dead_letter` ou `skip_channel`.
- Uma mensagem que não pode ser processada é rejeitada sozinha: ela vai para a fila de mensagens mortas e o resto do lote continua. Um evento cujo `data` está ausente ou não é um objeto é uma delas, com o motivo `event missing object data`.
- Todos os envios de um evento são renderizados e conferidos contra 262144 bytes de UTF-8 antes da primeira publicação, então um envio grande demais não publica nada.
- Uma queda do transporte pausa a leitura com esperas de 1, 2, 4 segundos até o teto e depois recupera uma mensagem por vez.
- `/health` responde 503 com `unavailable` até a primeira assinatura dar certo e enquanto o transporte está fora, 200 com `degraded` durante uma pausa ou recuperação, e 200 com `ok` nos demais casos.
- Na AWS, uma rejeição permanente copia a mensagem para `transport.dlq_urls` com o atributo `rejectionreason` e depois a apaga da fila.
- A entrega é pelo menos uma vez e os ids dos envios são determinísticos, então o consumidor do tópico de envios deduplica por `id`.

## Checklist de Prontidão para Produção

- Provisione fila SQS, DLQ, assinatura SNS e políticas IAM com Terraform `profile = "production"`.
- Incremente a versão semântica em `template.json` sempre que alterar um texto.
- Espere `/health` responder 200 antes de tratar o bloco como pronto, e alerte sobre mensagens na DLQ.
