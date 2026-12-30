# distribuidor

Lê eventos de um tópico e publica, em cada tópico de destino configurado, uma projeção do evento: só os campos que aquele destino precisa, no formato que ele espera.

É uma capacidade orientada a eventos. Quem a usa não importa código: escreve um arquivo de configuração, e os dois lados se falam pelos tópicos.

## O que não faz

- Não calcula, não agrega e não junta eventos. Um evento de entrada gera no máximo um evento por destino.
- Não transforma valor. O mapa só move e fixa valores.
- Não garante entrega única, nem que todos os destinos recebam no mesmo instante.
- Não lê mais de um tópico de origem por processo.

## Como rodar

Python 3.11 ou mais novo, só a biblioteca padrão. O bloco precisa de um transporte que cumpra `docs/CONTRATO-DO-TRANSPORTE.md`. Para desenvolver, use o `transporte-local`, em outro terminal, a partir de `ferramentas/transporte-local`:

```
python -m transporte_local
```

A partir desta pasta:

```
python -m distribuidor --config exemplos/configuracao.json
```

`GET http://127.0.0.1:8130/saude` responde `pronto` verdadeiro depois que a assinatura no tópico de origem foi criada. Só então inicie quem publica nele. Quem lê os destinos também precisa ter assinado antes.

| Código de saída | Significado |
| :---- | :---- |
| 2 | configuração inválida; o log cita o campo |
| 3 | a porta não pode ser aberta |

## Como configurar

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `DISTRIBUIDOR_CONFIG` | não tem | caminho do arquivo, se não vier em `--config` |
| `DISTRIBUIDOR_PORTA` | 8130 | porta de `/saude` |
| `DISTRIBUIDOR_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_URL` | o do arquivo, ou `http://127.0.0.1:8090` | sobrepõe `transporte.url` |

O arquivo segue `contrato/configuracao.schema.json`, e `exemplos/configuracao.json` é um completo. São obrigatórios `assinatura`, `origem.topico` e ao menos um destino, com `nome`, `topico`, `tipo` e `mapa`.

Cada campo do `mapa` tem uma de quatro formas:

| Forma | Sentido |
| :---- | :---- |
| `"$.identificador"` | caminho obrigatório: `$` lê de `data`, `@` lê do envelope |
| `{"$caminho": "$.motivo", "$padrao": null}` | caminho opcional, com o valor usado se a chave não existe |
| `{"$constante": "analise-aceita"}` | valor fixo |
| `{"a": ..., "b": ...}` | objeto aninhado, com as mesmas formas |

Dois campos opcionais do destino:

- `quando`, como `{"caminho": "$.decisao", "igual": "aceito"}`: o destino só recebe o evento em que a igualdade vale. O tipo conta, e caminho ausente é falso.
- `sem_assinante`: `recusar`, o padrão, segura o evento se ninguém assina o destino; `seguir` considera publicado.

Os dois campos de `pausa` são maiores que 0 e vão até 3600 segundos, que é o maior atraso que o transporte aceita.

O mapa é o lugar de tirar dado pessoal do que não precisa dele. No exemplo, o contato da pessoa não vai para nenhum destino.

## Exemplo

Saídas reais, com o `transporte-local` na porta 18090, o bloco na 18130 e uma assinatura `leitor` criada antes em cada destino. O JSON dos eventos está quebrado em linhas para caber.

Publicação de `exemplos/evento-aceito.json` na origem:

```
curl -s -X POST http://127.0.0.1:18090/v1/topicos/analises.decididas/mensagens -H "Content-Type: application/cloudevents+json" --data-binary @exemplos/evento-aceito.json
{"topico": "analises.decididas", "posicao": 1, "assinaturas": 1}
```

O evento lido em `contabil.lancamentos`:

```json
{"specversion": "1.0", "id": "b8ce8779-4660-5c0f-8807-7b700524c01d",
 "source": "urn:bloco:distribuidor:distribuidor-exemplo",
 "type": "exemplo.contabil.lancamento.solicitado.v1", "time": "2026-12-30T02:09:08Z",
 "datacontenttype": "application/json", "correlacao": "e88328ac-f55f-5a3e-a649-69c9c54f9c3c",
 "traceparent": "00-0af7651916cd43dd8448eb211c80319c-6bd6c0b43c34aae6-01",
 "origemtopico": "analises.decididas", "origemid": "dde4ab37-1000-5804-8f09-54bc21b380cb",
 "data": {"referencia": "pedido-0001", "valor_centavos": 12500, "natureza": "analise-aceita"},
 "subject": "pedido-0001"}
```

Em `analitico.saida` saiu outro evento, com `id` e `type` próprios e este `data`:

```json
{"identificador": "pedido-0001", "decisao": "aceito", "motivo": "dentro do limite",
 "canal_origem": "canal-a", "decidido_em": "2030-01-15T12:00:00Z"}
```

Depois, `exemplos/evento-sem-valor.json`, que não traz um campo obrigatório do mapa contábil. Nenhum destino o recebeu, ele foi para as mortas da origem, e o log do bloco disse o motivo sem citar valor:

```json
{"quando": "2026-12-30T02:09:08Z", "nivel": "erro", "bloco": "distribuidor", "mensagem": "mensagem rejeitada em definitivo", "motivo": "destino contabil: caminho $.valor_centavos ausente", "evento_id": "evento-sem-valor-0002"}
```

`GET /saude` no fim:

```json
{"bloco": "distribuidor", "versao": "1.0.0", "estado": "ok", "pronto": true, "dependencias": {"transporte": "ok"}, "contadores": {"lidos": 2, "confirmados": 1, "publicados": 2, "sem_destino": 0, "rejeitados": 0, "definitivos": 1, "sem_assinante": 0}}
```

## Como falha

O bloco reage depois que a decisão foi publicada. A falha dele atrasa as saídas e não impede o produto de decidir.

| Falha | O que o bloco faz | O que o consumidor faz |
| :---- | :---- | :---- |
| Processo fora do ar | Nada sai. Os eventos ficam na assinatura da origem | Reinicia |
| Transporte fora do ar | Fica `degradado` e tenta de novo no intervalo da pausa. Não gasta entrega | Nada |
| Um destino não aceita publicação | Não confirma, rejeita com atraso e pausa. Os destinos anteriores na ordem recebem repetição com o mesmo `id`; os seguintes esperam | Corrige o destino e reenvia as mortas |
| Destino sem assinante | Com `recusar`, igual à linha acima. Com `seguir`, confirma. Nos dois casos, avisa no log e soma em `sem_assinante` | Sobe quem lê o destino antes, ou escolhe `seguir` |
| Evento sem campo que o mapa exige | Não publica em nenhum destino. Rejeição definitiva, com destino e caminho no motivo | Corrige o produto ou o mapa e reenvia as mortas |
| Publicação recusada com 400 ou 413 | Rejeição definitiva: o mesmo evento seria recusado de novo. Os destinos anteriores já receberam | Reduz ou corrige o mapa e reenvia as mortas |
| Queda entre publicar e confirmar, ou falha na confirmação | Publica de novo em todos os destinos, com o mesmo `id` | Descarta `id` repetido |
| Prazo de visibilidade vencido antes da confirmação | Avisa no log. O evento volta e é publicado de novo, com o mesmo `id` | Descarta `id` repetido; aumenta `visibilidade_segundos` se for comum |
| Mapa errado que converte | Publica dado errado, sem aviso | Testa o mapa com eventos de exemplo antes de trocar a configuração |

**Quem lê um destino precisa descartar `id` repetido.** O `id` depende só da origem e do nome do destino. Mudar o nome de um destino muda o `id` dos eventos dele.

Limites da pausa, que começa em `pausa.inicial_segundos`, dobra a cada falha seguida e para em `pausa.maxima_segundos`:

- a mensagem em tratamento e as do mesmo lote perdem uma entrega na parada. Dali até uma confirmação, o bloco lê uma mensagem por vez, e só a que falhou perde as entregas seguintes;
- uma mensagem que sempre provoca falha temporária é reentregue até `max_entregas` e segura as outras em cada intervalo. Se for a única nessa situação, `max_entregas` for 2 ou mais e o bloco não reiniciar no meio, as outras do lote não vão para as mortas por causa dela;
- **várias mensagens que sempre falham, intercaladas com boas, podem levar boas para as mortas.** Cada confirmação devolve a leitura a `leitura.max`, e a próxima que falha tira mais uma entrega das que vieram atrás. Basta um destino com `quando` fora do ar enquanto os eventos dos outros destinos seguem chegando. Aumentar `max_entregas` adia o efeito, `leitura.max` igual a 1 evita a perda em lote ao preço de mais leituras, e um processo por destino isola a falha;
- **reinícios do bloco podem levar boas para as mortas, mesmo com uma só mensagem ruim.** A marca que manda ler uma mensagem por vez vive só em memória. Depois do reinício, a leitura volta a `leitura.max`, e as boas que vêm depois da ruim no lote perdem mais uma entrega. Elas vão para as mortas sem terem sido tratadas quando há um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: basta um com `max_entregas` 2, e são quatro seguidos com 5, o padrão. Se uma dessas pausas passa sem reinício, nenhuma boa se perde. Queda durante o tratamento da ruim também gasta uma entrega do lote e entra na conta; dois reinícios na mesma pausa contam como um. O código fica assim nesta versão, porque guardar a marca pediria estado em disco no bloco. `leitura.max` igual a 1 evita essa perda, ao preço de mais leituras; `max_entregas` maior só exige mais reinícios. Medido sobre o `transporte-local`, com uma ruim no lote; sobre a `ponte-de-transporte`, não;
- **com um destino que não aceita nenhuma publicação, os mesmos reinícios levam o lote inteiro para as mortas, sem nenhuma mensagem ruim.** Cada leitura depois de um reinício falha na primeira mensagem e gasta uma entrega de todas. A perda pede que a falha ainda dure na leitura seguinte ao último reinício. Aqui, `leitura.max` igual a 1 reduz a perda e não a elimina: a primeira da fila ainda pode chegar ao limite. Medido sobre o `transporte-local`, com o destino sem assinante e `recusar`;
- com `max_entregas` igual a 1, uma falha temporária manda para as mortas a mensagem que falhou e todas as que vinham depois dela no lote;
- a boa que foi para as mortas precisa ser reenviada junto com as outras, depois de corrigida a causa;
- sem assinante no destino, a mensagem usada como sonda vai para as mortas se ele não aparecer até o limite.

Os destinos de um processo param juntos: com o contábil fora, o analítico também não recebe. Para isolar, rode um processo por destino, cada um com a própria `assinatura`. O preço é operar mais processos.

As mortas ficam no transporte, em `GET /v1/topicos/<origem>/assinaturas/<assinatura>/mortas`. O bloco não as lê nem as reenvia. Os contadores de `/saude` vivem em memória e não mostram o desvio por limite de entregas; quem o mostra é o `/saude` do transporte.

Em `/saude`, `dependencias.transporte` é `ok` ou `indisponivel`. A dependência fica `indisponivel` na falha do transporte que causa a pausa e volta a `ok` na leitura seguinte que dá certo, com ou sem mensagem. O `estado` pode seguir `degradado` até a confirmação.

## Versão e evolução do contrato

A versão está só em `bloco.json`, e as mudanças, em `CHANGELOG.md`. Campo opcional novo é compatível. Remover campo, mudar tipo ou sentido sobe o primeiro número.

O formato de cada `data` publicado é do mapa, e não do bloco. Quem muda um mapa de forma incompatível troca o `tipo` para `v2` e mantém o antigo, em outro destino, pelo prazo combinado com quem lê.

Não há módulo Terraform: os tópicos de destino pertencem a quem os lê, e um módulo aqui mexeria em recurso de outro dono.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Os testes sobem o processo de verdade contra um substituto do transporte, em `testes/transporte_falso.py`. Rodadas de 30 de dezembro de 2026, no Windows:

| Python | Resultado |
| :---- | :---- |
| 3.15.3 | `Ran 45 tests`, `OK` |
| 3.11.9 | `Ran 45 tests`, `OK` |

Em Linux, os testes deste bloco, o verificador, a subida com os exemplos e o aceite com falhas passaram em contêiner `python:3.11-slim` (3.11.18), como diz o [README da raiz](../../README.md); os exemplos com `curl` não foram repetidos um a um lá.
