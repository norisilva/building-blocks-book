# catalogo

Lê o `bloco.json` de cada bloco e responde três perguntas: que blocos existem, o que um bloco faz e qual é o contrato dele. Pessoas consultam por HTTP; agentes de IA, por um servidor MCP sobre stdio.

## O que não faz

- Não cria, edita nem publica descritor. O descritor vive na pasta do bloco e muda por revisão de código.
- Não diz onde um bloco está rodando, não o instala nem o sobe.
- Não valida o conteúdo dos contratos: devolve o arquivo como está.
- Não controla acesso. Por padrão, escuta só em `127.0.0.1`.
- Não recarrega descritor. Descritor novo ou alterado pede reinício.

## Como rodar

Precisa de Python 3.11 ou mais novo, sem nenhuma outra dependência. A partir de `blocos/catalogo`:

```
python -m catalogo
python -m catalogo mcp
```

O primeiro comando serve HTTP. O segundo fala MCP por stdin e stdout, e quem o inicia é a aplicação cliente do agente.

## Como configurar

Só por variável de ambiente. O modo MCP lê apenas `CATALOGO_RAIZES`.

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `CATALOGO_PORTA` | 8100 | porta HTTP; 0 pede uma porta livre |
| `CATALOGO_HOST` | 127.0.0.1 | interface |
| `CATALOGO_RAIZES` | a pasta `blocos/` do repositório | pastas onde procurar `*/bloco.json`, separadas por `;` no Windows e `:` no Linux |

Longe do repositório, o catálogo precisa de uma cópia do `bloco.json` e da pasta `contrato/` de cada bloco em `CATALOGO_RAIZES`.

O processo encerra com código 2 se a porta ou o argumento é inválido, e com código 3 se a porta não pode ser aberta.

## Exemplo por HTTP

Saídas reais, de 29 de dezembro de 2026, com Python 3.15.3 no Windows. A busca foi refeita em 30 de dezembro, com a `idempotencia` na 1.0.1.

```
$ curl "http://127.0.0.1:8100/v1/blocos?busca=duplicidade"
{"blocos": [{"nome": "idempotencia", "titulo": "Idempotência", "versao": "1.0.1", "estado": "estavel", "forma": "servico-de-rede", "proposito": "Diz se uma chave já foi processada, para que a reentrega não vire efeito duplicado."}]}

$ curl http://127.0.0.1:8100/v1/blocos/inexistente
{"type": "urn:bloco:catalogo:erro:bloco-inexistente", "title": "Bloco inexistente", "status": 404, "detail": "Veja os nomes em /v1/blocos."}
```

`GET /v1/blocos/idempotencia` devolve o descritor inteiro, e `GET /v1/blocos/idempotencia/contratos/api`, o contrato de nome `api`. A lista também aceita `forma=`; valor fora da lista, ou vazio, recebe 422.

A busca ignora acento e maiúscula e casa com parte de palavra, mas não reduz a palavra ao radical: `reentregar` não encontra `idempotencia`, que declara `reentrega`. Uma variação só é achada se o bloco a traz em um dos campos lidos. `comunicacoes` encontra `comunicacao` porque está em `palavras_chave`.

## Exemplo por MCP

`exemplos/consulta-mcp.jsonl` traz dois pedidos: `server/discover` e uma chamada de `buscar_blocos` com o texto `duplicidade`.

```
python -m catalogo mcp < exemplos/consulta-mcp.jsonl
Get-Content exemplos/consulta-mcp.jsonl | python -m catalogo mcp
```

A primeira linha é para bash, e a segunda, para PowerShell. Resposta real ao segundo pedido, de 30 de dezembro de 2026, em uma linha só na saída e aqui quebrada para leitura, sem o campo `content`, que repete o mesmo JSON como texto:

```
{"jsonrpc": "2.0", "id": 2, "result": {
  "structuredContent": {"blocos": [{"nome": "idempotencia", "titulo": "Idempot\u00eancia", "versao": "1.0.1", "estado": "estavel", "forma": "servico-de-rede", "proposito": "Diz se uma chave j\u00e1 foi processada, para que a reentrega n\u00e3o vire efeito duplicado."}]},
  "isError": false, "resultType": "complete",
  "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "catalogo", "version": "1.0.0"}}}}
```

As ferramentas são `buscar_blocos`, `descrever_bloco` e `obter_contrato`, todas de leitura.

## Como falha e o que o consumidor faz

O catálogo não está no caminho de nenhuma mensagem. Fora do ar, nenhum produto para; o que para é a descoberta.

| Falha | O que se vê | O que o consumidor faz |
| :---- | :---- | :---- |
| Processo HTTP fora do ar | conexão recusada | lê o `bloco.json` e a pasta `contrato/` direto no repositório |
| Descritor malformado ou incompleto | só aquele bloco some; `/saude` responde 200 com `degradado` e diz o arquivo e o motivo | o time responsável pelo bloco corrige o descritor |
| Nenhum descritor válido ou raiz ilegível | o processo sobe, `/saude` responde 503 com `indisponivel` e a busca devolve lista vazia | corrige `CATALOGO_RAIZES` ou os descritores |
| Arquivo de contrato ausente ou que não é um objeto JSON válido | 404 no HTTP e `isError` no MCP, só para aquele contrato | avisa o time responsável pelo bloco |
| Processo MCP encerrado | o agente perde as ferramentas | a aplicação cliente reinicia o processo e repete o pedido |
| Descritor desatualizado | nenhum erro, e a informação está errada | confere a versão contra o `/saude` do bloco |

A última linha é o risco que mais importa: quem confia num descritor errado configura errado, e o catálogo não tem como perceber.

Descritor recusado, na prática. A saída é real, mas com o caminho e a lista de campos encurtados em `...`; os blocos citados ainda estavam sendo escritos:

```
$ curl http://127.0.0.1:8100/saude
{"bloco": "catalogo", "versao": "1.0.0", "estado": "degradado", "pronto": true, "dependencias": {}, "contadores": {"consultas": 3}, "recusados": [{"arquivo": "...\\blocos\\comunicacao\\bloco.json", "motivo": "campo obrigatório ausente: esquema, titulo, ..."}, {"arquivo": "...\\blocos\\ingestao\\bloco.json", "motivo": "campo obrigatório ausente: esquema, titulo, ..."}]}
```

Erro HTTP sai em `application/problem+json`. Método diferente de `GET` recebe 405; endereço que não pode ser lido, 400; falha interna, 500, com o tipo do erro só no log.

`NaN`, `Infinity` e número que estoura o ponto flutuante, como `1e999`, não passam: o descritor que os traz é recusado sozinho, e o contrato que os traz responde 404. Assim, um arquivo com defeito não estraga a lista para quem usa um leitor de JSON estrito.

## Versão e evolução do contrato

A versão está só no `bloco.json` e aparece em `/saude` e no `serverInfo` do MCP. O contrato são três arquivos em `contrato/`: `openapi.json`, `mcp.json` e `bloco.schema.json`, que vale para o descritor de todos os blocos.

Acrescentar campo opcional é compatível. Remover campo, mudar tipo ou mudar sentido sobe o primeiro número. Tornar obrigatório um campo do descritor também quebra: o catálogo lê a lista do esquema e passa a recusar quem não o traz. Toda mudança entra no `CHANGELOG.md`.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

| Python | Resultado, em 29 de dezembro de 2026, no Windows |
| :---- | :---- |
| 3.15.3 | 45 testes, `OK` |
| 3.11.9 | 45 testes, `OK` |

Em Linux, os testes deste bloco, o verificador, a subida com os exemplos e o aceite com falhas passaram em contêiner `python:3.11-slim` (3.11.18), como diz o [README da raiz](../../README.md); os exemplos com `curl` não foram repetidos um a um lá.

Não testado: a conexão com uma aplicação cliente MCP real. Os testes de MCP usam um cliente próprio, que inicia o processo e troca linhas com ele.
