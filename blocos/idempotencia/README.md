# idempotencia

Diz se uma chave já foi processada, para que a reentrega de uma mensagem não vire efeito duplicado. É um serviço de rede, só com a biblioteca padrão do Python, e guarda o estado em um arquivo SQLite.

```
(não existe) --reservar--> em_andamento --concluir--> concluida --(validade)--> (não existe)
                               |
                               +--liberar ou fim do prazo da reserva--> (não existe)
```

O consumidor reserva a chave, faz o efeito e conclui. Se desistir antes do efeito, libera.

## O que não faz

- Não guarda o resultado do processamento, só o estado da chave.
- Não garante exatamente uma vez. Reduz a janela de duplicidade ao intervalo entre o efeito e a conclusão.
- Não decide o que é a chave nem separa consumidores. Quem chama põe o próprio nome no começo da chave e responde por ela ser única.
- Não autentica quem chama. Por padrão, só escuta em `127.0.0.1`.
- Não replica dados nem roda em mais de uma instância sobre o mesmo arquivo.

## Como rodar

A partir desta pasta, com Python 3.11 ou mais novo:

```
python -m idempotencia
```

## Como configurar

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `IDEMPOTENCIA_PORTA` | 8120 | porta HTTP; 0 pede uma porta livre |
| `IDEMPOTENCIA_HOST` | 127.0.0.1 | interface |
| `IDEMPOTENCIA_DADOS` | `dados-locais` | pasta do arquivo `chaves.sqlite` |

Porta inválida ou pasta de dados que não abre encerra com código 2; porta ocupada, com código 3.

Os prazos vão em cada reserva, e o corpo é opcional: `reserva_segundos` (padrão 60, de 0,1 a 3600) e `validade_segundos` (padrão 86400, de 1 a 2592000), contada a partir da conclusão.

## Exemplo

Saída real, copiada de uma execução da versão 1.0.0 em 29 de dezembro de 2026, no Windows, com Python 3.15.3. A resposta de `/saude` foi copiada de novo em 30 de dezembro, já na 1.0.1. Os cabeçalhos `Server`, `Date` e `Content-Length` foram omitidos.

Reservar uma chave nova. O `dono` só aparece aqui; guarde-o para concluir ou liberar.

```
$ curl -si -X PUT http://127.0.0.1:8120/v1/chaves/app-exemplo:pedido-0001 --data @exemplos/reserva.json
HTTP/1.0 201 Created
Content-Type: application/json

{"estado": "em_andamento", "expira_em": "2026-12-30T02:07:52Z", "dono": "39ec650c06570b7d38008cb246a54bc2"}
```

A mesma mensagem chega de novo, com a primeira ainda em processamento:

```
$ curl -si -X PUT http://127.0.0.1:8120/v1/chaves/app-exemplo:pedido-0001
HTTP/1.0 409 Conflict
Retry-After: 60
Content-Type: application/json

{"estado": "em_andamento", "expira_em": "2026-12-30T02:07:52Z"}
```

Concluir, depois do efeito:

```
$ curl -si -X POST http://127.0.0.1:8120/v1/chaves/app-exemplo:pedido-0001/conclusao -d '{"dono": "39ec650c06570b7d38008cb246a54bc2"}'
HTTP/1.0 204 No Content
```

A partir daí, a reentrega recebe 200 e não deve repetir o efeito:

```
$ curl -si -X PUT http://127.0.0.1:8120/v1/chaves/app-exemplo:pedido-0001
HTTP/1.0 200 OK
Content-Type: application/json

{"estado": "concluida", "expira_em": "2026-12-31T02:06:52Z"}
```

Saúde:

```
$ curl -s http://127.0.0.1:8120/saude
{"bloco": "idempotencia", "versao": "1.0.1", "estado": "ok", "pronto": true, "dependencias": {}, "contadores": {"reservas": 1, "repetidas": 2, "conclusoes": 1, "liberacoes": 0}}
```

Com o arquivo de chaves retirado enquanto o processo rodava:

```
$ curl -si -X PUT http://127.0.0.1:8120/v1/chaves/app-exemplo:pedido-0003
HTTP/1.0 503 Service Unavailable
Content-Type: application/problem+json

{"type": "urn:bloco:idempotencia:erro:armazenamento-indisponivel", "title": "Armazenamento indisponível", "status": 503, "detail": "O arquivo de chaves não abre."}
```

O log da mesma execução traz um resumo da chave, nunca a chave nem o `dono`:

```
{"quando": "2026-12-30T02:06:49Z", "nivel": "info", "bloco": "idempotencia", "mensagem": "escutando", "host": "127.0.0.1", "porta": 8120}
{"quando": "2026-12-30T02:06:51Z", "nivel": "info", "bloco": "idempotencia", "mensagem": "chave reservada", "chave_resumo": "51012839f86b"}
```

## Como falha

Uma instância atende vários consumidores, no caminho de cada mensagem. Se ela cai, todos são atingidos no mesmo instante. O bloco não chama nenhum outro, e a falha não passa de quem o consulta.

| Falha | O que o bloco faz | O que o consumidor faz |
| :---- | :---- | :---- |
| Processo fora do ar | Nada responde. As chaves gravadas valem quando ele volta | Decide antes, na própria configuração: para até o bloco voltar, ou segue sem a verificação e marca o evento |
| Processo lento | Não se protege da lentidão | Usa prazo curto na chamada e trata o estouro como indisponibilidade |
| Arquivo ilegível ou apagado com o processo de pé | Responde 503 nas operações e em `/saude`; não recria o arquivo vazio. Volta sozinho se o arquivo voltar | O mesmo que com o processo fora do ar |
| Arquivo travado por outro processo | Espera e responde 503. O prazo pedido ao SQLite é de 1 s, mas no Windows a resposta levou cerca de 1,8 s. Os pedidos simultâneos esperam em fila, e cada um pode gastar esse prazo. Volta sozinho quando a trava sai | Usa prazo na chamada, com folga sobre essa espera se quiser ver o 503, e trata o 503 ou o estouro como processo fora do ar |
| Arquivo perdido e processo reiniciado | Começa vazio: toda chave volta a ser nova | Conta com efeito idempotente ou aceita a repetição |
| Consumidor reserva e cai | A reserva vence e a chave volta a ser nova | Nada: a reentrega encontra a chave livre |
| A resposta 201 se perde depois de gravada | A chave fica em andamento, e o `dono` não é informado de novo. Reservar responde 409 até a reserva vencer | Espera o `Retry-After` e reserva de novo. Uma reserva mais curta encurta essa espera |
| Consumidor conclui ou libera depois do prazo | A conclusão responde 409 se outro já reservou, ou 404 se ninguém reservou. A reserva do outro não muda | Usa reserva maior que o tempo do processamento e trata essas respostas como aviso: o efeito já foi feito |
| Consumidor faz o efeito e cai antes de concluir | A reserva vence, e a reentrega repete o efeito. É o limite do desenho | Mantém o efeito idempotente, ou aceita a janela |
| Um consumidor enche o armazenamento | Apaga a chave vencida quando ela é tocada de novo e ao iniciar; não há limpeza de fundo | Usa validade proporcional à janela de reentrega da origem |
| Versão com defeito | O erro chega a todos de uma vez | A troca de versão passa primeiro pelo consumidor de menor risco |

Parar protege contra o efeito duplicado e custa disponibilidade; seguir faz o contrário. O bloco não escolhe pelo consumidor, porque a resposta depende do efeito.

## Contrato e versão

O contrato está em `contrato/openapi.json`. A versão do bloco fica só no `bloco.json`, e `/saude` a devolve.

- Campo opcional novo é mudança compatível. O consumidor ignora campo de resposta que não conhece.
- Remover campo, mudar o tipo ou o sentido quebra o contrato, sobe o primeiro número da versão e pede uma rota nova, `/v2`.
- Todo erro usa `application/problem+json`. O consumidor decide pelo `status` e pelo `type`; `title` e `detail` são texto para pessoas.
- Corpo de pedido com mais de 4096 bytes responde 413. Acima de 1 MiB, a conexão pode cair antes de o consumidor ler a resposta.
- Toda mudança entra no `CHANGELOG.md`.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Rodado em 29 de dezembro de 2026, no Windows: 32 testes, `OK` com Python 3.15.3 e `OK` com Python 3.11.9. Em Linux, os testes deste bloco, o verificador, a subida com os exemplos e o aceite com falhas passaram em contêiner `python:3.11-slim` (3.11.18), como diz o [README da raiz](../../README.md); os exemplos com `curl` não foram repetidos um a um lá.

## Terraform

Nenhuma linha deste bloco usa o que o módulo cria. O módulo em `terraform/` mostra o que o bloco precisa fora do modo local e não o torna pronto para a nuvem: falta escrever a implementação de `armazem.py` para a tabela. Ela precisará comparar `expira_em` na leitura, porque a expiração nativa pode atrasar.

- Entradas: `nome_da_tabela` e `rotulos`.
- Saídas: `nome_da_tabela`, `identificador_da_tabela` e `identificador_da_politica`.
- O provedor, o motivo e o custo de saída estão em `terraform/EXCECAO.md`.

Conferência de 29 de dezembro de 2026, com Terraform 1.17.3 e um emulador local do provedor. Os caminhos dos binários estão em `docs/AMBIENTE-DE-CONSTRUCAO.md`.

| Pasta | Comando | Resultado |
| :---- | :---- | :---- |
| `terraform/` | `terraform init -backend=false` e `terraform validate` | `Success! The configuration is valid.` |
| `terraform/exemplo/` | `tflocal init` e `tflocal validate` | `Success! The configuration is valid.` |
| `terraform/exemplo/` | `tflocal apply -auto-approve` | `Apply complete! Resources: 2 added, 0 changed, 0 destroyed.` |
| qualquer uma | `aws --profile localstack dynamodb describe-table --table-name exemplo-idempotencia` | tabela presente, `chave` como `HASH`, cobrança `PAY_PER_REQUEST` |
| qualquer uma | `aws --profile localstack dynamodb describe-time-to-live --table-name exemplo-idempotencia` | `ENABLED`, no campo `expira_em` |
| `terraform/exemplo/` | `tflocal destroy -auto-approve` | `Destroy complete! Resources: 2 destroyed.` A tabela e a política não aparecem mais |

O `apply` no emulador prova que os recursos são criados e ligados entre si. Não prova permissão, custo nem comportamento de produção: o emulador não cobra política de acesso. Nada foi aplicado em conta real.
