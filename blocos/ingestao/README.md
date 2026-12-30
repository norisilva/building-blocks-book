# ingestao

Roda ao lado do produto, lê N tópicos, entrega ao produto um evento canônico e rastreável por HTTP e publica a resposta dele. O produto não conhece o transporte, o formato de cada origem nem a reentrega.

**Não faz:** não decide nada de negócio, não valida regra de domínio, não converte valor (o mapa só move e fixa), não garante ordem nem entrega única, não atende mais de um produto por processo. O detalhe está em `ESPEC.md`.

## Como rodar

Precisa de Python 3.11 ou mais novo, sem instalar nada. A partir desta pasta, com o transporte e o produto de pé e com quem lê o tópico de saída já assinado:

```
python -m ingestao --config exemplos/configuracao.json
```

O processo anuncia a porta no stderr e responde `GET /saude` nela.

| Código de saída | Motivo |
| :---- | :---- |
| 2 | configuração inválida; o log cita o campo |
| 3 | a porta não pôde ser aberta |

## Como configurar

`exemplos/configuracao.json` é uma configuração completa sem `idempotencia`. O esquema está em `contrato/configuracao.schema.json`, e os padrões e as regras entre campos, na `ESPEC.md`.

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `INGESTAO_CONFIG` | não tem | caminho do arquivo, se `--config` não vier |
| `INGESTAO_PORTA` | 8110 | porta de `/saude`; 0 pede uma porta livre |
| `INGESTAO_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_URL` | o do arquivo, ou `http://127.0.0.1:8090` | sobrepõe `transporte.url` |

O mapa monta o `data` canônico. Cada campo recebe um caminho obrigatório (`"$.pedido.id"`), um opcional (`{"$caminho": "$.cliente.email", "$padrao": null}`), uma constante (`{"$constante": "canal-a"}`) ou um objeto aninhado. `@.id` lê do envelope de origem.

## Exemplo executado

Rodado em 29 de dezembro de 2026, com Python 3.15.3, o `transporte-local` de verdade e um produto mínimo que responde `{"resultado": "aceito"}`. Portas livres e pasta de dados temporária. O arquivo `exemplos/pedido-canal-a.json` foi publicado em `pedidos.canal-a`.

Para repetir, use quatro terminais. Se o desafio estiver de pé, encerre-o antes: ele usa as mesmas portas, e o exemplo mudaria as contagens dele. No primeiro, a partir de `ferramentas/transporte-local`:

```
python -m transporte_local
```

No segundo, a partir desta pasta, o produto, que escuta na porta 8200, ou na de `PRODUTO_PORTA`, e imprime cada evento recebido:

```
python exemplos/produto_minimo.py
```

No terceiro, assine a saída antes de subir o bloco:

```
curl -X PUT http://127.0.0.1:8090/v1/topicos/analises.decididas/assinaturas/leitor-exemplo -H "Content-Type: application/json" -d "{}"
python -m ingestao --config exemplos/configuracao.json
```

No quarto, com o bloco de pé, publique o pedido e leia a decisão. No PowerShell, use `curl.exe`:

```
curl http://127.0.0.1:8090/v1/topicos/pedidos.canal-a/mensagens -H "Content-Type: application/cloudevents+json" --data-binary "@exemplos/pedido-canal-a.json"
curl http://127.0.0.1:8090/v1/topicos/analises.decididas/assinaturas/leitor-exemplo/leituras -H "Content-Type: application/json" -d "{}"
```

Esta sequência foi rodada em 30 de dezembro de 2026, em portas livres. As saídas abaixo são da primeira rodada; `time`, `traceparent` e portas mudam a cada vez.

Anúncio do processo:

```json
{"quando": "2026-12-30T02:08:46Z", "nivel": "info", "bloco": "ingestao", "mensagem": "escutando", "host": "127.0.0.1", "porta": 58491}
```

Requisição que o produto recebeu, em `POST /v1/eventos`:

```json
{
  "specversion": "1.0",
  "source": "urn:bloco:ingestao:produto-exemplo",
  "type": "exemplo.analise.solicitada.v1",
  "time": "2026-12-30T02:08:47Z",
  "datacontenttype": "application/json",
  "correlacao": "e88328ac-f55f-5a3e-a649-69c9c54f9c3c",
  "traceparent": "00-3b5f54033a990e664d15ff2e1f4bd664-77584c19aaddb150-01",
  "id": "f6b841f3-54cd-58ff-81f4-d914a5af57f5",
  "subject": "pedido-0001",
  "origemtopico": "pedidos.canal-a",
  "origemid": "a-778",
  "recebidoem": "2026-12-30T02:08:47Z",
  "entregas": 1,
  "data": {
    "identificador": "pedido-0001",
    "valor_centavos": 12500,
    "canal_origem": "canal-a",
    "contato": {
      "email": "cliente@example.com",
      "telefone": null
    }
  }
}
```

Evento lido em `analises.decididas`:

```json
{
  "specversion": "1.0",
  "source": "urn:bloco:ingestao:produto-exemplo",
  "type": "exemplo.analise.decidida.v1",
  "time": "2026-12-30T02:08:47Z",
  "datacontenttype": "application/json",
  "correlacao": "e88328ac-f55f-5a3e-a649-69c9c54f9c3c",
  "traceparent": "00-3b5f54033a990e664d15ff2e1f4bd664-64abfb20c3ae87cc-01",
  "subject": "pedido-0001",
  "id": "dde4ab37-1000-5804-8f09-54bc21b380cb",
  "origemtopico": "pedidos.canal-a",
  "origemid": "a-778",
  "data": {
    "resultado": "aceito"
  }
}
```

Depois o produto passou a responder 503 e outro pedido foi publicado. `GET /saude` do bloco durante a pausa:

```json
{"bloco": "ingestao", "versao": "1.0.0", "estado": "degradado", "pronto": true, "dependencias": {"transporte": "ok", "destino": "indisponivel"}, "contadores": {"lidos": 2, "confirmados": 1, "entregues": 1, "publicados": 1, "rejeitados": 1, "definitivos": 0, "sem_assinante": 0, "duplicados": 0}}
```

Com o produto de volta, sem reiniciar nada:

```json
{"bloco": "ingestao", "versao": "1.0.0", "estado": "ok", "pronto": true, "dependencias": {"transporte": "ok", "destino": "ok"}, "contadores": {"lidos": 3, "confirmados": 2, "entregues": 2, "publicados": 2, "rejeitados": 1, "definitivos": 0, "sem_assinante": 0, "duplicados": 0}}
```

## O que o produto responde

| Resposta | Efeito |
| :---- | :---- |
| `200` com objeto JSON válido, sem `NaN` | o objeto vira o `data` do evento de saída |
| `204` | nada é publicado; a mensagem é confirmada |
| `422` | rejeição definitiva, sem nova tentativa |
| qualquer outra, falha de conexão ou fim do prazo | falha temporária: volta com atraso, e o bloco entra em pausa |

O prazo, `destino.tempo_limite_segundos`, é contado desde o início da conexão e corta a leitura da resposta: resposta que chega em gotas não o estica. Conexão e envio não descontam o tempo já gasto: cada operação de rede deles tem o prazo inteiro. Se elas também demoram, a troca passa do valor configurado. O evento de saída tem de caber no limite do transporte, que no transporte local é de 256 KiB. Acima dele a publicação é recusada, a mensagem gasta as entregas, e o `/saude` aponta o transporte.

O produto também responde 200 em `/saude` quando pode receber. É a sonda da pausa.

## Como falha

Há uma instância por produto, e a falha de uma não atinge os outros. O risco concentrado é que todo evento do produto passa por aqui.

| Falha | O que o bloco faz | O que o consumidor faz |
| :---- | :---- | :---- |
| Processo fora do ar | nada; as mensagens esperam no transporte | reinicia o processo |
| Produto fora do ar ou lento | pausa e sonda a saúde do produto | corrige o produto; a leitura volta sozinha. Reiniciar o bloco com o produto ainda fora gasta entregas do lote: veja os limites da pausa |
| Mensagem que o mapa não converte | rejeição definitiva, com o caminho no motivo; as outras seguem | corrige a origem ou o mapa e reenvia as mortas |
| Mapa errado, mas que converte | nada: não há isolamento automático | testa o mapa com eventos de exemplo antes de trocar a configuração |
| Transporte fora do ar | fica `degradado` e tenta de novo; não gasta entrega | nada |
| Transporte perdeu a assinatura | recria e segue | confere o que foi publicado enquanto ela não existia: essas mensagens não chegam |
| Saída sem assinante | com `recusar`, pausa e tenta de novo; com `seguir`, avisa e confirma | sobe quem lê a saída antes da `ingestao` |
| `idempotencia` fora do ar | com `recusar`, pausa; com `seguir`, entrega com `duplicidadeverificada` falso | escolhe o preço na configuração |
| `idempotencia` recusa o pedido, com `400`, `404` ou `422` | pausa, com log do status, mesmo com `seguir`: ela está de pé, e o erro é de configuração | corrige `idempotencia` na configuração e reenvia as mortas |
| Falha que o código não previu | registra o tipo do erro, devolve a mensagem com atraso e pausa | investiga pelo `evento_id` do log |
| Queda entre publicar e confirmar | a mensagem volta, e a saída sai com o mesmo `id` | descarta `id` repetido |
| Lote lento | devolve o que não cabe na visibilidade | reduz `leitura.max` se o log `lote lento` se repete |

Limites da pausa:

- A mensagem em tratamento e as do mesmo lote perdem uma entrega a cada parada.
- Uma mensagem que sempre provoca falha temporária, com o produto saudável, volta até o limite de entregas e segura as outras em cada intervalo. Se for a única assim no tópico, `max_entregas` for 2 ou mais e o bloco não reiniciar no meio, só ela vai para as mortas: depois de uma falha, o bloco lê aquele tópico uma mensagem por vez até confirmar alguma dele. Os outros tópicos seguem com `leitura.max`. O preço é vazão menor nesse período. O produto evita isso com `422`.
- Com várias mensagens assim no mesmo tópico, uma boa ainda pode ir para as mortas sem chegar ao produto. Cada confirmação devolve a leitura a `leitura.max`, a ruim seguinte falha, e as boas do mesmo lote perdem mais uma entrega. `leitura.max` igual a 1 evita isso, ao preço de vazão menor sempre.
- **Reinícios do bloco podem levar boas para as mortas, mesmo com uma só mensagem ruim.** A marca que manda ler uma mensagem por vez vive só em memória. Depois do reinício, a leitura daquele tópico volta a `leitura.max`, e as boas que vêm depois da ruim no lote perdem mais uma entrega. Elas vão para as mortas sem terem sido tratadas quando há um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: basta um com `max_entregas` 2, e são quatro seguidos com 5, o padrão. Se uma dessas pausas passa sem reinício, nenhuma boa se perde. Queda durante o tratamento da ruim também gasta uma entrega do lote e entra na conta; dois reinícios na mesma pausa contam como um. O código fica assim nesta versão, porque guardar a marca pediria estado em disco no bloco. `leitura.max` igual a 1 evita essa perda, ao preço de mais leituras; `max_entregas` maior só exige mais reinícios. Medido sobre o `transporte-local`, com uma ruim no lote; sobre a `ponte-de-transporte`, não.
- **Com o produto ou a `idempotencia` fora do ar, os mesmos reinícios levam o lote inteiro para as mortas, sem nenhuma mensagem ruim.** Cada leitura depois de um reinício falha na primeira mensagem e gasta uma entrega de todas. A perda pede um reinício em cada uma das primeiras `max_entregas` menos 1 pausas e a dependência ainda fora na leitura seguinte ao último. Sem reinício e com `max_entregas` de 2 ou mais, o bloco só sonda, e nenhuma se perde enquanto a sonda falha. Aqui, `leitura.max` igual a 1 reduz a perda e não a elimina: a primeira da fila ainda pode chegar ao limite. Quem sobe e desce o bloco junto com o produto deve esperar o produto responder em `/saude` antes de subir o bloco. Medido sobre o `transporte-local`, com o produto em `503`; com a `idempotencia` fora, não.
- Só a confirmação encerra a leitura de uma em uma. Depois de uma falha, uma sequência de rejeições definitivas é lida uma por vez.
- A confirmação em qualquer tópico devolve o intervalo ao inicial. Com um tópico saudável e outro com a mensagem ruim, a pausa não cresce.
- Com `max_entregas` igual a 1, uma falha temporária manda para as mortas a mensagem que falhou e todas as que vinham depois dela no lote.
- Sem assinante na saída, a mensagem usada como sonda chega ao limite de entregas se ele não aparecer.
- **`recusar` protege só o primeiro leitor da saída.** O bloco recusa publicar quando não há nenhum assinante, e não quando falta um deles. Se um leitor já assinou e outro não, a decisão sai, a mensagem é confirmada e o leitor atrasado perde o que saiu antes. A decisão só não se perde para ninguém se todos os leitores criaram a assinatura antes de a `ingestao` começar a ler.

A conta do lote lento considera o prazo do produto. Não inclui os prazos da `idempotencia` nem do transporte: se eles também demoram, a mensagem pode reaparecer antes da confirmação e ser entregue duas vezes.

## Versão e evolução do contrato

A versão está só no `bloco.json`. Campo opcional novo é compatível. Remover campo, mudar o tipo ou o sentido sobe o primeiro número. Formato de `data` incompatível ganha novo `type`, com `v2`. As mudanças ficam no `CHANGELOG.md`.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Rodado em 29 de dezembro de 2026, no Windows. Em Linux, os testes deste bloco, o verificador, a subida com os exemplos e o aceite com falhas passaram em contêiner `python:3.11-slim` (3.11.18), como diz o [README da raiz](../../README.md); os exemplos com `curl` não foram repetidos um a um lá.

| Versão | Resultado |
| :---- | :---- |
| Python 3.15.3 | `Ran 60 tests`, `OK` |
| Python 3.11.9 | `Ran 60 tests`, `OK` |

Os testes usam substitutos do transporte, do produto e da `idempotencia`, escritos em `testes/`. A integração com a `idempotencia` de verdade foi rodada à parte, em 30 de dezembro de 2026, nas duas versões de Python: o mesmo pedido publicado duas vezes chegou ao produto uma vez, e `/saude` mostrou `duplicados` igual a 1.

## Tamanho

O código tem 811 linhas não vazias, o dobro da meta inicial de 400. Quase metade está na validação da configuração, que cita o campo errado, e no ciclo, que trata cada falha de um jeito: pausa com sonda, chave de idempotência, lote lento e mensagem ruim. Cortar para caber na meta tiraria um desses comportamentos.

## Terraform

Nenhuma linha deste bloco usa o que o módulo cria. Falta o adaptador que troca o cliente do transporte local pelo do broker, e ele não foi escrito. O módulo em `terraform/` mostra o que o bloco precisa fora do modo local e não o torna pronto para a nuvem.

Para cada tópico já existente, o módulo cria uma fila de assinatura, uma de mensagens mortas, o desvio depois de `max_entregas`, a ligação com o tópico e a permissão de entrega, além de uma política de leitura para o bloco. O provedor, o motivo e o custo de saída estão em `terraform/EXCECAO.md`.

Conferido em 29 de dezembro de 2026, com Terraform 1.17.3 e LocalStack 2026.12.2. Os caminhos dos binários estão em `docs/AMBIENTE-DE-CONSTRUCAO.md`. Com `AWS_PROFILE=localstack`, a partir de `terraform/exemplo/`:

| Passo | Resultado |
| :---- | :---- |
| `tflocal init -input=false` | terminou sem erro |
| `tflocal validate` | `Success! The configuration is valid.` |
| `terraform init -backend=false` e `terraform validate`, em `terraform/` | `Success! The configuration is valid.` |
| `tflocal apply -auto-approve -input=false` | `Apply complete! Resources: 11 added, 0 changed, 0 destroyed.` |
| `aws sqs list-queues --queue-name-prefix ingestao-exemplo` | quatro filas: a de assinatura e a de mortas de cada um dos dois tópicos |
| `aws sns publish --topic-arn <topico do canal a> --message '{"id":"a-778"}'` | devolveu `MessageId` |
| `aws sqs receive-message --queue-url <fila do canal a>` | uma mensagem, com `Body` igual a `{"id":"a-778"}` |
| `tflocal destroy -auto-approve -input=false` | `Destroy complete! Resources: 11 destroyed.` |

O `apply` no emulador prova que os recursos são criados e ligados entre si. Não prova permissão, custo nem comportamento de produção: o emulador não cobra política de acesso. O desvio para a fila de mortas não foi exercitado, e nada foi aplicado em conta real.
