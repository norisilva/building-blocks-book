# Especificação - Bloco de Idempotência v2.0.0

Idioma - [English](SPEC.md) | [Português (BR)](SPEC.pt-BR.md)

## Escopo Funcional

- Reservar uma chave com prazos de reserva e de retenção via `PUT /v1/keys/{key}`.
- Concluir uma reserva ativa via `POST /v1/keys/{key}/completion`.
- Liberar uma reserva ativa via `DELETE /v1/keys/{key}?owner=...`.
- Consultar o estado de uma chave via `GET /v1/keys/{key}`.
- Expor prontidão, estado e contadores via `GET /health`.

## Comportamento HTTP

- Reservar uma chave nova ou vencida responde 201 com o token do dono, enviado uma única vez.
- Reservar uma chave concluída responde 200 com o registro da chave.
- Reservar uma chave que outro chamador detém responde 409 com `Retry-After` e um documento de problema do tipo `key-in-progress`, cujos membros de extensão `key_status` e `expires_at` descrevem a reserva.
- Liberar uma chave ausente ou vencida responde 204 e não altera nada.
- Um método que a rota não aceita responde 405 com o cabeçalho `Allow`, e o contrato declara essa resposta para todo método. `HEAD` não é aceito.
- O `Content-Type` não é examinado: o corpo é sempre lido como JSON em UTF-8.
- `GET /health` responde 200 com estado `ok`, ou 503 com estado `unavailable` quando o armazenamento não responde. O campo `ready` só é verdadeiro com estado `ok`, e `dependencies.storage` repete o estado do armazenamento.

Todo erro é um documento `application/problem+json` da RFC 9457, e cada tipo de problema tem um único status HTTP.

| Tipo de problema | Status | Quando |
| --- | --- | --- |
| `malformed-body` | 400 | O corpo não é JSON em UTF-8 ou está truncado, ou o `Content-Length` está ausente, inválido ou repetido |
| `invalid-key` | 400 | A chave fere a política de chaves |
| `not-found` | 404 | Rota desconhecida, ou chave ausente ou vencida |
| `method-not-allowed` | 405 | A rota existe e não aceita o método |
| `key-in-progress` | 409 | Outro chamador detém a reserva |
| `owner-mismatch` | 409 | O token do dono não é o da reserva |
| `already-completed` | 409 | A chave já foi concluída |
| `payload-too-large` | 413 | O corpo passa de `http.max_body_bytes` |
| `invalid-body` | 422 | O corpo é JSON mas não é um objeto, ou tem campo ausente ou desconhecido |
| `invalid-ttl` | 422 | Um prazo não é número ou está fora da política de TTL |
| `missing-owner` | 422 | O token do dono está vazio, ou ausente na consulta da liberação |
| `internal-error` | 500 | Um defeito inesperado; a causa vai só para o log |
| `storage-unavailable` | 503 | O armazenamento não responde ou está mal configurado |

Pedidos recusados pelo interpretador HTTP antes de se conhecer a rota usam os tipos `bad-request`, `request-timeout`, `uri-too-long`, `request-header-fields-too-large` e `http-version-not-supported`.

## Limites Operacionais

- O bloco não garante execução exatamente uma vez. Se o chamador cai depois do efeito e antes de concluir, a reserva vence e a reentrega repete o efeito. O consumidor mantém o efeito idempotente ou aceita essa janela.
- A reserva é um prazo, e não uma trava sobre o trabalho. Um chamador que ultrapassa a própria reserva pode rodar ao mesmo tempo que o dono seguinte; a conclusão tardia é recusada, o efeito tardio não é desfeito.
- O backend `memory` perde todas as chaves ao reiniciar. O backend `sqlite` preserva as chaves entre reinícios, em uma máquina e com um processo por arquivo. Só o backend `dynamodb` aceita várias instâncias.
- Arquivo SQLite perdido significa que toda chave volta a ser nova, e as mensagens reentregues são processadas como novas.
- Os contadores de `/health` ficam em memória, começam em zero a cada reinício e não são compartilhados entre instâncias.
- O servidor para de forma limpa no SIGTERM, no Ctrl+C e, no Windows, no Ctrl+Break: deixa de aceitar conexões, fecha o socket de escuta e sai com código 0. Um pedido que estava sendo respondido nesse instante não é drenado, e o chamador vê a conexão quebrada; a reserva que ele tinha acabado de obter vence com o prazo dela.
- A chave vencida é removida quando tocada e por uma limpeza que roda no máximo uma vez por minuto durante as reservas. Não há thread de fundo, e por isso uma instância ociosa mantém linhas vencidas em disco. No DynamoDB, o TTL nativo as remove com o atraso do serviço.
- O vencimento usa o relógio da instância. Com várias instâncias, a diferença de relógio entre elas alonga ou encurta a reserva nessa mesma medida.
- Arquivo SQLite travado responde 503 depois de `storage.sqlite_timeout_seconds`: a espera pela trava dentro do processo e a espera pelo arquivo dividem um prazo único, contado uma vez para as chamadas simultâneas.
- O bloco não tem autenticação nem TLS. Quem alcança a porta pode reservar e ler chaves, e o token do dono apenas separa um chamador do outro.
- A configuração é entrada confiável. A conferência da expressão da chave é um orçamento estático e conservador de custo para a expressão escrita pelo operador, e não uma garantia contra toda expressão: ela lê a expressão como a biblioteca padrão a interpreta, calcula o custo da comparação em uma chave de `key_policy.max_length` caracteres como inícios vezes escolhas vezes comprimento, em que o grupo em que a expressão entra e a iteração de um corpo repetido que não seja um único caractere contam, cada um, mais um passo do comprimento, e recusa o custo acima de `2000000`. Recusa de imediato a expressão com mais de 256 caracteres, o comentário embutido, o modo verboso, a retrorreferência, o grupo condicional, o lookahead e o lookbehind, o quantificador variável sobre algo que não seja um único caractere ou classe de caracteres, a repetição com contagem acima de 1 de algo que pode casar com a cadeia vazia, os grupos aninhados em mais de 8 níveis, e o que não consegue analisar; sem o analisador da biblioteca padrão (`re._parser`), recusa toda expressão. Recusa também expressões inofensivas: `^[a-z]+-[a-z]+-[0-9]+$` vira `^[a-z]{1,20}-[a-z]{1,20}-[0-9]{1,12}$`, `^\w+@\w+\.\w+$` vira `^\w{1,24}@\w{1,24}\.\w{2,12}$` e `^[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*$` vira `^[A-Za-z0-9._:-]+$`. A expressão aceita mais lenta encontrada levou 0.03 s em uma chave de 1024 caracteres na máquina de desenvolvimento; esse é o pior caso achado por busca dirigida e fuzzing, e não um máximo provado.
- O cliente que desconecta é registrado no nível `info`, e não em `error`.

## Restrições Arquiteturais

- Arquitetura Hexagonal estrita `domain/`, `ports/`, `application/`, `adapters/`, `config/`, `bootstrap.py`.
- `KeyRepository` plugável com suporte a `sqlite`, `memory` e `dynamodb` opcional.
- `KeyPolicy` e `TtlPolicy` personalizáveis e validados contra `contracts/config.schema.json`.
- Somente biblioteca padrão. O `boto3` é importado dentro do adaptador `dynamodb` e declarado em `block.json` como dependência opcional.
