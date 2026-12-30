# comunicacao

Lê eventos de um tópico, escolhe o modelo de mensagem pela regra configurada, preenche o texto de cada canal e publica um pedido de envio por canal. É uma capacidade orientada a eventos: ninguém a chama, e a porta serve só para `/saude`.

## O que não faz

- Não envia SMS, WhatsApp nem e-mail. Publica o pedido, e outro sistema envia.
- Não guarda consentimento, preferência de contato nem lista de bloqueio.
- Não monta HTML, não calcula e não tem condição dentro do modelo.
- Não descarta evento repetido. O pedido repetido sai com o mesmo `id`, e quem envia descarta.

## Como rodar

Só a biblioteca padrão. O bloco precisa de um transporte que cumpra `docs/CONTRATO-DO-TRANSPORTE.md`. Em um terminal, a partir de `ferramentas/transporte-local`:

```
python -m transporte_local
```

Em outro, a partir desta pasta:

```
python -m comunicacao --config exemplos/configuracao.json
```

## Exemplo

As requisições abaixo foram executadas em 29 de dezembro de 2026, no Windows, com os dois processos nas portas padrão, o bloco e o `transporte-local`. As respostas são as reais, da versão 1.0.0; só a do pedido foi quebrada em linhas. No PowerShell, use `curl.exe`. Se o desafio estiver de pé, encerre-o antes: ele usa as mesmas portas e os mesmos tópicos, e o exemplo mudaria as contagens dele.

1. Cria a assinatura do sistema de envio. Sem ela, o bloco não dá o pedido como publicado.

```
curl -X PUT http://127.0.0.1:8090/v1/topicos/comunicacoes.envios/assinaturas/envio-exemplo -H "Content-Type: application/json" -d "{}"
```

```json
{"max_entregas": 5, "visibilidade_segundos": 30}
```

2. Publica uma decisão.

```
curl http://127.0.0.1:8090/v1/topicos/analises.decididas/mensagens -H "Content-Type: application/cloudevents+json" --data-binary "@exemplos/evento-aceito.json"
```

```json
{"topico": "analises.decididas", "posicao": 1, "assinaturas": 1}
```

3. Lê o pedido como o sistema de envio leria.

```
curl http://127.0.0.1:8090/v1/topicos/comunicacoes.envios/assinaturas/envio-exemplo/leituras -H "Content-Type: application/json" -d "{}"
```

```json
{"mensagens": [{"recibo": "r-6e16fc4c28f94254ab88cdcd33771227", "entregas": 1, "evento": {
  "specversion": "1.0", "id": "246430da-10d3-5c19-9cc4-d043fc996c80",
  "source": "urn:bloco:comunicacao:comunicacao-exemplo", "type": "exemplo.comunicacao.solicitada.v1",
  "time": "2026-12-30T02:07:38Z", "datacontenttype": "application/json", "subject": "pedido-0001",
  "correlacao": "e88328ac-f55f-5a3e-a649-69c9c54f9c3c",
  "traceparent": "00-0af7651916cd43dd8448eb211c80319c-50fac8c1561f37f4-01",
  "origemtopico": "analises.decididas", "origemid": "decisao-0001",
  "data": {"canal": "email", "destinatario": "pessoa@example.com", "assunto": "Pedido pedido-0001 aprovado",
    "corpo": "Olá.\n\nA análise do pedido pedido-0001 terminou e ele foi aprovado.",
    "modelo": "analise-aceita", "versao_modelo": "1.0.0"}}}]}
```

4. Consulta a saúde.

```
curl http://127.0.0.1:8140/saude
```

```json
{"bloco": "comunicacao", "versao": "1.0.0", "estado": "ok", "pronto": true, "dependencias": {"transporte": "ok"}, "modelos": {"analise-recusada": "1.0.0", "analise-aceita": "1.0.0"}, "contadores": {"lidos": 1, "confirmados": 1, "publicados": 1, "sem_regra": 0, "sem_destinatario": 0, "rejeitados": 0, "definitivos": 0, "sem_assinante": 0}}
```

O stderr do bloco, da subida até o transporte ser encerrado de propósito:

```json
{"quando": "2026-12-30T02:07:36Z", "nivel": "info", "bloco": "comunicacao", "mensagem": "escutando", "host": "127.0.0.1", "porta": 8140}
{"quando": "2026-12-30T02:07:39Z", "nivel": "aviso", "bloco": "comunicacao", "mensagem": "em pausa: ler: sem resposta valida", "segundos": 2}
```

Em outra rodada, em portas livres, `exemplos/evento-recusado.json` gerou dois pedidos, um de SMS e um de e-mail. Com o transporte encerrado, `/saude` passou a `degradado`, ainda com status 200.

Em `/saude`, `dependencias.transporte` é `ok` ou `indisponivel`. Com a saída sem assinante, `estado` fica `degradado` e a dependência segue `ok`, porque o transporte respondeu; o contador `sem_assinante` mostra a causa. A dependência fica `indisponivel` quando uma chamada ao transporte falha, fora a recusa pelo conteúdo (400 ou 413), e volta a `ok` na leitura seguinte que dá certo, com ou sem mensagem. A devolução aceita durante a falha não a muda.

## Como configurar

O arquivo é o de `exemplos/configuracao.json`, e o esquema, com os padrões, é `contrato/configuracao.schema.json`. Caminho relativo em `modelos_dir` parte da pasta do arquivo.

Com `leitura.espera_segundos` igual a 0 e a fila vazia, o bloco consulta o transporte sem intervalo. Use 0 só em teste.

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `COMUNICACAO_CONFIG` | não tem | caminho do arquivo, no lugar de `--config` |
| `COMUNICACAO_PORTA` | 8140 | porta de `/saude`; 0 pede uma porta livre |
| `COMUNICACAO_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_URL` | o do arquivo, ou `http://127.0.0.1:8090` | endereço do transporte |

Cada modelo é uma pasta com `modelo.json`, que traz a versão e os canais, e um `<canal>.txt` por canal. `{{$.campo}}` lê de `data`, e `{{@.atributo}}`, do envelope. O arquivo de e-mail começa com `Assunto: ...` e uma linha em branco. Os modelos são lidos ao iniciar, e a troca pede reinício.

| Código de saída | Significado |
| :---- | :---- |
| 1 | falha interna; o log traz só o tipo do erro |
| 2 | configuração, endereço do transporte ou modelo inválido; o log diz o quê |
| 3 | porta indisponível |

## Como falha e o que o consumidor faz

O bloco age depois da decisão publicada. A falha dele atrasa a comunicação e não impede a decisão.

| Falha | O que o bloco faz | O que o consumidor faz |
| :---- | :---- | :---- |
| Processo fora do ar | Nada sai; as decisões esperam na assinatura, se ela já foi criada | Reinicia |
| Campo ausente ou de tipo errado, SMS acima do limite, assunto com quebra de linha, texto que não cabe em UTF-8 | Não publica em canal nenhum e rejeita em definitivo, com motivo que diz onde está o erro, sem o valor | Corrige o modelo ou o produto e reenvia as mensagens mortas |
| Transporte responde 400 ou 413 à publicação | Rejeição definitiva, porque repetir não resolve. Se um canal já foi publicado, ele não é desfeito | Reduz o texto ou corrige o evento e reenvia |
| Publicação falha por outro motivo | Não confirma, devolve o lote com atraso e entra em pausa, que dobra até o máximo. Depois lê uma mensagem por vez até confirmar uma | Descarta o `id` repetido: o canal já publicado sai de novo |
| Queda entre publicar e confirmar | Publica de novo, com o mesmo `id` | Descarta o `id` repetido |
| Tópico de saída sem assinante | Com `recusar`, trata como falha temporária; com `seguir`, confirma. Nos dois casos soma em `sem_assinante` | Sobe o sistema de envio antes deste bloco |
| Nenhuma regra casa | Confirma e soma em `sem_regra` | Acompanha o contador |
| Ninguém a avisar | Pula o canal sem destinatário; se todos forem pulados, confirma e soma em `sem_destinatario` | Acompanha o contador |
| Modelo ausente ou incompleto | Não sobe: código 2 | Corrige a pasta de modelos |
| Transporte fora do ar | Fica `degradado` e tenta de novo no ritmo da pausa | Nada |
| Texto errado no modelo | Nada: todos recebem o texto errado | Revisa o modelo como código. `versao_modelo` diz quem recebeu qual texto |

Limites da pausa:

- A mensagem em tratamento e as do mesmo lote perdem uma entrega na parada. Da falha até a próxima confirmação, o bloco lê com `max` igual a 1, e só a mensagem lida arrisca a entrega.
- Uma mensagem que sempre provoca falha temporária é reentregue até o limite de entregas e segura as outras durante cada intervalo. Se for a única nessa situação, `max_entregas` for 2 ou mais e o bloco não reiniciar no meio, ela não leva as outras do lote para as mortas.
- **Várias mensagens assim, intercaladas com boas, podem levar boas para as mortas.** Cada confirmação devolve a leitura a `leitura.max`, a ruim seguinte falha, e as boas que vinham depois dela no lote perdem mais uma entrega. Aumentar `max_entregas` adia o efeito. `leitura.max` igual a 1 evita a perda em lote, ao preço de mais leituras.
- **Reinícios do bloco podem levar boas para as mortas, mesmo com uma só mensagem ruim.** A marca que manda ler uma mensagem por vez vive só em memória. Depois do reinício, a leitura volta a `leitura.max`, e as boas que vêm depois da ruim no lote perdem mais uma entrega. Elas vão para as mortas sem terem sido tratadas quando há um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: basta um com `max_entregas` 2, e são quatro seguidos com 5, o padrão. Se uma dessas pausas passa sem reinício, nenhuma boa se perde. Queda durante o tratamento da ruim também gasta uma entrega do lote e entra na conta; dois reinícios na mesma pausa contam como um. O código fica assim nesta versão, porque guardar a marca pediria estado em disco no bloco. `leitura.max` igual a 1 evita essa perda, ao preço de mais leituras; `max_entregas` maior só exige mais reinícios. Medido sobre o `transporte-local`, com uma ruim no lote; sobre a `ponte-de-transporte`, não.
- **Com a saída sem aceitar nenhuma publicação, os mesmos reinícios levam o lote inteiro para as mortas, sem nenhuma mensagem ruim.** Cada leitura depois de um reinício falha na primeira mensagem e gasta uma entrega de todas. A perda pede que a falha ainda dure na leitura seguinte ao último reinício. Aqui, `leitura.max` igual a 1 reduz a perda e não a elimina: a primeira da fila ainda pode chegar ao limite. Medido sobre o `transporte-local`, com a saída sem assinante e `recusar`.
- Com `max_entregas` igual a 1, uma falha temporária manda para as mortas a mensagem que falhou e todas as que vinham depois dela no lote.
- A boa que foi para as mortas pode não ter gerado comunicação nenhuma. Ela precisa ser reenviada junto com as outras, depois de corrigida a causa.
- Depois de uma falha de publicação, `/saude` segue `degradado` até a próxima confirmação, mesmo com a fila vazia. Já `dependencias.transporte` volta a `ok` na primeira leitura que dá certo.
- Sem assinante na saída, a mensagem usada como sonda chega às mortas se ele não aparecer.

O log não traz destinatário, assunto, corpo nem valor de `data`. O tópico de saída traz todos eles: restrinja o acesso a quem envia.

## Versão e evolução do contrato

A versão está só no `bloco.json`. Campo opcional novo é compatível. Remover campo, mudar tipo ou sentido sobe o primeiro número, e formato de `data` incompatível ganha novo `type`, com `v2`. A versão do modelo é independente da versão do bloco. As mudanças ficam em `CHANGELOG.md`.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Rodadas de 30 de dezembro de 2026, no Windows:

| Python | Resultado |
| :---- | :---- |
| 3.15.3 | `Ran 44 tests`, `OK` |
| 3.11.9 | `Ran 44 tests`, `OK` |

Os testes usam um transporte substituto, em `testes/transporte_falso.py`. Em Linux, os testes deste bloco, o verificador, a subida com os exemplos e o aceite com falhas passaram em contêiner `python:3.11-slim` (3.11.18), como diz o [README da raiz](../../README.md); os exemplos com `curl` não foram repetidos um a um lá.
