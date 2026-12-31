# Building Block de Idempotência

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Propósito e Fronteira

Controla chaves já processadas por meio de reservas temporárias e da retenção de chaves concluídas, para que entregas de ao menos uma vez não gerem efeitos duplicados. Não executa regra de negócio nem chama outros building blocks.

## Golden Path em 60 Segundos

```bash
cd blocks/idempotency
python -m idempotency
```

Reserve, consulte e conclua uma chave com padrões seguros sobre SQLite.

```bash
curl -X PUT http://127.0.0.1:8120/v1/keys/order-001 -H "Content-Type: application/json" -d "{}"
```

## Níveis de Personalização

| Nível | Foco | Exemplos de Configuração |
| --- | --- | --- |
| Básico | Padrões do Golden Path | Sem arquivo obrigatório, backend SQLite, reserva de 60s, retenção de 24h |
| Intermediário | Políticas e limites | `key_policy.pattern`, `key_policy.namespace_prefix`, `ttl_policy.default_lease_seconds`, `http.max_body_bytes` |
| Avançado | Backend em nuvem e IaC | `storage.backend` igual a `dynamodb` com [terraform/main.tf](terraform/main.tf) e `profile = "production"` |

## Referência de Configuração

O arquivo é JSON, validado contra [contracts/config.schema.json](contracts/config.schema.json). Chave desconhecida é recusada em qualquer nível, e um booleano nunca é aceito onde se espera um número.

| Campo | Padrão | Significado |
| --- | --- | --- |
| `storage.backend` | `sqlite` | Um entre `sqlite`, `memory`, `dynamodb` |
| `storage.sqlite_filename` | `keys.sqlite` | Nome simples de arquivo dentro do diretório de dados; separador de caminho é recusado |
| `storage.sqlite_timeout_seconds` | `1.0` | Espera total por um arquivo travado, um prazo único dividido entre as chamadas simultâneas |
| `storage.dynamodb_table_name` | nenhum | Obrigatório quando o backend é `dynamodb` |
| `storage.dynamodb_region` | `us-east-1` | Região da tabela |
| `storage.dynamodb_endpoint_url` | nenhum | Endpoint alternativo, por exemplo um emulador local |
| `storage.dynamodb_hash_key_name` | `key` | Atributo da chave de partição; precisa ser diferente do atributo de TTL |
| `storage.dynamodb_ttl_attribute_name` | `expires_at` | Atributo usado pelo TTL nativo da tabela |
| `storage.local_emulator` | `false` | Envia credenciais fictícias a um emulador; exige um endpoint e fica desligado em produção |
| `key_policy.pattern` | `^[A-Za-z0-9._:-]+$` | Expressão regular que toda chave precisa atender |
| `key_policy.max_length` | `200` | Tamanho máximo da chave, até 1024; a expressão não precisa trazer o tamanho |
| `key_policy.namespace_prefix` | vazio | Prefixo somado a toda chave gravada |
| `ttl_policy.default_lease_seconds` | `60` | Reserva usada quando o chamador não informa |
| `ttl_policy.min_lease_seconds` | `0.1` | Menor reserva que o chamador pode pedir |
| `ttl_policy.max_lease_seconds` | `3600` | Maior reserva que o chamador pode pedir |
| `ttl_policy.default_retention_seconds` | `86400` | Retenção da chave concluída quando o chamador não informa |
| `ttl_policy.min_retention_seconds` | `1` | Menor retenção que o chamador pode pedir |
| `ttl_policy.max_retention_seconds` | `2592000` | Maior retenção que o chamador pode pedir |
| `http.host` | `127.0.0.1` | Endereço de escuta |
| `http.port` | `8120` | Porta de escuta; `0` escolhe uma livre |
| `http.max_body_bytes` | `4096` | Limite do corpo do pedido, contado em bytes |
| `http.request_timeout_seconds` | `30` | Prazo de socket de um pedido |
| `observability.key_hash_algorithm` | `sha256` | Um entre `sha256`, `sha512`, `blake2b`; a chave só aparece no log como resumo |

A expressão da chave é conferida antes de o processo subir. A configuração é entrada confiável: a conferência é um orçamento estático e conservador de custo para a expressão escrita pelo operador, e não é garantia contra toda expressão. Ela lê a expressão como a biblioteca padrão a interpreta, nunca o texto, e calcula o custo da comparação em uma chave de `key_policy.max_length` caracteres como inícios vezes escolhas vezes comprimento. Os inícios valem 1, porque a chave é comparada inteira. As escolhas multiplicam os tamanhos que cada quantificador variável pode assumir e as alternativas de cada alternância. O comprimento é o número de passos que a expressão percorre com as repetições expandidas: um por caractere, mais um por grupo em que entra e mais um por iteração de um corpo repetido que não seja um único caractere. O custo acima de `2000000` é recusado. A expressão aceita mais lenta encontrada na máquina de desenvolvimento levou 0.03 s em uma chave de 1024 caracteres; esse é o pior caso achado por busca dirigida e fuzzing, e não um máximo provado.

É recusado de imediato, qualquer que seja o custo: a expressão com mais de 256 caracteres, o comentário embutido (os caracteres `(?#` em qualquer ponto da expressão), o modo verboso, a retrorreferência, o grupo condicional, o lookahead e o lookbehind, o quantificador variável (`*`, `+`, `?`, `{m,n}`, `{n,}`) sobre algo que não seja um único caractere ou classe de caracteres, a repetição com contagem acima de 1 de algo que pode casar com a cadeia vazia (como `(?:\b){3}` ou `(?:a?){2}`), os grupos aninhados em mais de 8 níveis, e a expressão que a conferência não consegue analisar. A conferência precisa do analisador da biblioteca padrão (`re._parser`, Python 3.11 ou mais novo); sem ele, toda expressão é recusada. Um grupo ou uma alternância pode levar contagem exata, como `(?:ab){3}`.

O orçamento recusa também expressões comuns e inofensivas, e a mensagem de erro diz o motivo e a reescrita. Cada segmento variável multiplica o custo, e por isso a chave com vários segmentos pede quantificadores limitados e curtos. A última reescrita abaixo é mais frouxa que a original, porque deixa de proibir o separador repetido.

| Recusada com o `max_length` padrão | Reescrita aceita |
| :--- | :--- |
| `^[a-z]+-[a-z]+-[0-9]+$` | `^[a-z]{1,20}-[a-z]{1,20}-[0-9]{1,12}$` |
| `^\w+@\w+\.\w+$` | `^\w{1,24}@\w{1,24}\.\w{2,12}$` |
| `^[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*$` | `^[A-Za-z0-9._:-]+$` |

As variáveis de ambiente prevalecem sobre o arquivo e passam pelas mesmas regras de validação.

| Variável | Substitui |
| --- | --- |
| `IDEMPOTENCY_CONFIG` | Caminho do arquivo de configuração, quando `--config` não é informado |
| `IDEMPOTENCY_HOST` | `http.host` |
| `IDEMPOTENCY_PORT` | `http.port` |
| `IDEMPOTENCY_DATA` | Diretório de dados do arquivo SQLite, `local-data` por padrão |
| `IDEMPOTENCY_STORAGE_BACKEND` | `storage.backend` |
| `IDEMPOTENCY_DYNAMODB_TABLE` | `storage.dynamodb_table_name` |
| `AWS_REGION` | `storage.dynamodb_region` |
| `AWS_ENDPOINT_URL` | `storage.dynamodb_endpoint_url` |

O bloco roda só com a biblioteca padrão. O backend `dynamodb` é a única parte que pede um pacote de terceiros, o `boto3`, declarado como dependência opcional em `block.json` e importado apenas quando esse backend é escolhido.

## Quando Usar e Quando Sair do Golden Path

- Use quando reentregas podem duplicar cobranças, lançamentos contábeis ou envios externos.
- Não use quando a operação de destino já for naturalmente idempotente.

## Contratos

- Contrato OpenAPI - [contracts/openapi.json](contracts/openapi.json)
- Esquema JSON de configuração - [contracts/config.schema.json](contracts/config.schema.json)

Todo erro é um documento `application/problem+json` da RFC 9457. A lista dos tipos de problema está em [SPEC.pt-BR.md](SPEC.pt-BR.md).

## Modos de Falha e Recuperação

Uma instância atende vários consumidores no caminho de cada mensagem, e por isso uma queda atinge todos ao mesmo tempo. O bloco não chama nenhum outro, e a falha não passa de quem o consulta.

| Falha | O que o bloco faz | O que o consumidor faz |
| --- | --- | --- |
| Processo fora do ar | Nada responde; as chaves gravadas voltam a valer quando ele retorna | Decide antes, na própria configuração, entre parar até o bloco voltar e seguir sem a verificação |
| Armazenamento indisponível | Responde 503 em toda operação e em `/health`; volta sozinho quando o armazenamento retorna | O mesmo que com o processo fora do ar |
| Arquivo SQLite travado por outro processo | Espera até `storage.sqlite_timeout_seconds` no total e responde 503 | Usa na chamada um prazo acima dessa espera e trata o 503 como processo fora do ar |
| Arquivo SQLite perdido | Não o recria enquanto roda; depois de reiniciar começa vazio, e toda chave volta a ser nova | Mantém o efeito idempotente ou aceita a repetição |
| Armazenamento mal configurado | Responde 503 e registra `reason=storage-configuration` com a causa; a causa não vai para o chamador | O operador corrige nome da tabela, permissões ou credenciais |
| Chamador reserva e cai | A reserva vence e a chave volta a ser nova | Nada; a reentrega encontra a chave livre |
| A resposta 201 se perde | A chave fica em andamento e o token do dono não é enviado de novo; reservar responde 409 com `Retry-After` | Espera e reserva de novo; uma reserva mais curta encurta a espera |
| Chamador conclui ou libera depois de vencida a reserva | Responde 409 se outro reservou, 404 se ninguém reservou; a reserva do outro não muda | Usa reserva maior que o tempo do processamento e trata essas respostas como aviso |
| Chamador cai depois do efeito e antes de `/completion` | A reserva vence e a reentrega repete o efeito | Mantém o efeito idempotente ou aceita a janela |

Parar protege contra o efeito duplicado e custa disponibilidade; seguir faz o contrário. O bloco não escolhe pelo consumidor, porque a resposta depende do efeito.

## Checklist de Prontidão para Produção

- Use o backend `dynamodb` com Terraform `profile = "production"` para criptografia KMS, PITR e proteção contra exclusão.
- Mantenha `storage.local_emulator` desligado; as credenciais vêm da cadeia padrão do provedor.
- Adicione autenticação e TLS de plataforma ao expor fora de `127.0.0.1`.
- Monitore os contadores de `/health` e os alarmes de throttling do DynamoDB.
