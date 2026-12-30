# ESPEC: catalogo

Forma: serviço de rede. Porta padrão 8100. Sem Terraform.

Leia antes: `docs/ARQUITETURA.md`, seções 7.2 a 7.10. O que está lá vale aqui e não é repetido.

## O que faz

Lê o descritor `bloco.json` de cada bloco e responde três perguntas: que blocos existem, o que um bloco faz e qual é o contrato dele. Responde a pessoas por HTTP e a agentes de IA por um servidor MCP sobre stdio.

É o bloco que sustenta a tese do repositório: quem constrói um produto encontra a capacidade pronta antes de escrevê-la.

## O que não faz

- Não cria, edita nem publica descritor. O descritor vive na pasta do bloco e muda por revisão de código.
- Não mede uso, não aprova consumidor e não controla acesso.
- Não instala nem sobe bloco.
- Não valida os contratos que serve. Devolve o arquivo como está.
- Não oferece recursos nem prompts de MCP, só ferramentas.
- Não é registro: nenhum bloco se publica nele por API. Ele lê `bloco.json` e a pasta `contrato/` de cada bloco em disco. Rodar o catálogo longe do repositório pede uma cópia desses arquivos nas pastas de `CATALOGO_RAIZES`. É um limite à implantação independente, aceito em `docs/ARQUITETURA.md`, seção 9.

## Descritor

`bloco.json` segue `docs/ARQUITETURA.md`, seção 7.2. `forma` é `servico-de-rede`, `usa` é vazio, e `contratos`, `proposito` e o mínimo de `palavras_chave` são os da tabela daquela seção.

## Contrato

- `contrato/openapi.json`: a API HTTP (OpenAPI 3.1).
- `contrato/bloco.schema.json`: o formato do descritor (JSON Schema 2020-12). Vale para todos os blocos do repositório.
- `contrato/mcp.json`: a revisão seguida, o texto de `instructions` e, no campo `tools`, as ferramentas no formato exato da resposta de `tools/list`.

### HTTP

| Rota | Resposta |
| :---- | :---- |
| `GET /v1/blocos?busca=&forma=` | lista resumida: `nome`, `titulo`, `versao`, `estado`, `forma`, `proposito` |
| `GET /v1/blocos/{nome}` | o descritor inteiro |
| `GET /v1/blocos/{nome}/contratos/{contrato}` | o arquivo do contrato com aquele `nome` no descritor, como JSON |
| `GET /saude` | saúde, com a lista de descritores recusados |

A busca, igual no HTTP e no MCP:

1. Normaliza o texto pedido e o texto de cada bloco: minúsculas e sem acento, com `unicodedata`.
2. Quebra o texto pedido em termos, em tudo o que não é letra nem dígito. Descarta os termos com menos de três caracteres e os desta lista: `para`, `com`, `que`, `uma`, `por`, `dos`, `das`, `nos`, `nas`, `sem`. Termo repetido conta uma vez.
3. O texto de um bloco é a junção de `nome`, `titulo`, `proposito`, `palavras_chave`, `quando_usar`.
4. Um termo casa com um bloco se aparece dentro do texto do bloco, como parte de palavra: `duplic` casa com `duplicidade`.
5. Entram no resultado os blocos com ao menos um termo casado, ordenados pelo número de termos casados, do maior para o menor, e, no empate, pelo nome.
6. Busca vazia, ausente ou em que todos os termos foram descartados devolve todos os blocos, por nome.

`forma` presente e vazia é valor fora da lista: 422 no HTTP e `isError` no MCP. Exceção não prevista em uma rota responde 500 em `application/problem+json`, com o tipo do erro só no log.

A busca não reduz palavra ao radical: o termo `comunicacoes` não casa com o texto `comunicacao`. O bloco `comunicacao` só é encontrado por `comunicacoes` porque traz a variação em `palavras_chave`. Por isso `docs/ARQUITETURA.md`, seção 7.2, fixa um vocabulário mínimo de `palavras_chave`, com as variações que o cenário usa.

O que o catálogo confere em cada descritor, ao carregar:

- é JSON, em UTF-8, com ou sem marca de ordem de bytes. `NaN`, `Infinity`, `-Infinity`, número que estoura o ponto flutuante, como `1e999`, e texto sem forma em UTF-8 são recusados, porque sairiam na resposta como algo que um cliente estrito não lê. A mesma leitura vale para o arquivo de contrato e para a linha recebida no MCP;
- traz os campos da lista `required` de `contrato/bloco.schema.json`, e `forma`, `estado` e `contratos[].tipo` têm um dos valores aceitos ali. O catálogo lê essas listas do arquivo de esquema ao iniciar, e não as repete no código; é a mesma fonte que a regra `R02` do `verificador` usa;
- `nome` é igual ao nome da pasta e não repete o de outro descritor já aceito;
- cada item de `contratos` tem `nome`, `tipo` e `caminho`; os nomes não se repetem dentro do bloco; o caminho fica dentro da pasta do bloco.

O catálogo não confere o tipo de cada campo além disso. Descritor que falha em qualquer item é recusado sozinho.

### MCP

O servidor segue a revisão **2026-07-28** do Model Context Protocol, lida em modelcontextprotocol.io em 29 de dezembro de 2026. Inicia com `python -m catalogo mcp` e fala por stdio.

Regras da revisão que o servidor cumpre:

- Uma mensagem JSON-RPC 2.0 por linha, em UTF-8, sem quebra de linha dentro da mensagem. No stdout só sai mensagem MCP; log vai para o stderr.
- Não há sessão nem abertura. Cada pedido traz, em `params._meta`, `io.modelcontextprotocol/protocolVersion` e `io.modelcontextprotocol/clientCapabilities`. Pedido sem um dos dois recebe o erro `-32602`. O uso desse código para esse caso em stdio é decisão deste projeto: não foi conferido na especificação.
- As versões atendidas são `2026-07-28` e `2025-11-25`, nessa ordem. É a lista de `supportedVersions` e de `data.supported`. A especificação mostra as duas versões nessa lista para servidor que atende as duas eras; aqui isso é seguido como decisão de projeto. Um pedido sem sessão que traga `2025-11-25` em `_meta` é atendido no formato da revisão 2026-07-28.
- Versão de protocolo fora dessa lista recebe o erro `-32022`, com `data.supported` e `data.requested`.
- `server/discover` responde `supportedVersions`, `capabilities` com `tools`, `instructions`, `ttlMs` e `cacheScope`.
- Todo resultado traz `resultType: "complete"` e, em `_meta`, `io.modelcontextprotocol/serverInfo`.
- `tools/list` devolve as ferramentas sempre na mesma ordem, com `ttlMs` e `cacheScope: "public"`.
- `tools/call` devolve `content`, com o JSON serializado em um bloco de texto, e `structuredContent`, conforme o `outputSchema`.
- Ferramenta desconhecida é erro de protocolo, `-32602`. Bloco não encontrado é erro de execução: resultado com `isError: true` e um texto que diz o que tentar.
- Método desconhecido recebe `-32601`; linha que não é JSON recebe `-32700`, sem `id`.
- Notificação, que é mensagem sem `id`, nunca recebe resposta.
- O processo termina quando o stdin fecha.

Compatibilidade com clientes anteriores. A revisão 2026-07-28 permite ao servidor atender também quem abre com `initialize`. O servidor faz isso para a revisão **2025-11-25**: responde a `initialize` com `protocolVersion`, `capabilities` e `serverInfo`, ignora `notifications/initialized`, responde a `ping` com resultado vazio e, depois dessa abertura, atende `tools/list` e `tools/call` sem exigir `_meta`. Se o cliente pede outra versão no `initialize`, o servidor responde `2025-11-25`, como manda aquela revisão. É o único estado que o processo guarda. A decisão existe porque não se sabe qual revisão a aplicação do leitor fala; o custo é de poucas dezenas de linhas.

Ferramentas:

| Nome | Argumentos | Devolve |
| :---- | :---- | :---- |
| `buscar_blocos` | `texto` (opcional), `forma` (opcional) | a lista resumida, igual à do HTTP |
| `descrever_bloco` | `nome` | o descritor inteiro |
| `obter_contrato` | `nome`, `contrato` | o conteúdo do arquivo do contrato com aquele nome no descritor |

As três são de leitura e trazem a anotação `readOnlyHint`. O texto de `instructions` diz ao agente para procurar no catálogo antes de escrever código que consome tópico, converte formato, evita duplicidade, distribui evento ou monta comunicação.

## Configuração

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `CATALOGO_PORTA` | 8100 | porta HTTP |
| `CATALOGO_HOST` | 127.0.0.1 | interface |
| `CATALOGO_RAIZES` | a pasta `blocos/` do repositório | pastas onde procurar `*/bloco.json`, separadas pelo separador de caminhos do sistema |

Não há arquivo de configuração. O modo MCP lê só `CATALOGO_RAIZES`.

Os descritores são lidos uma vez, ao iniciar. Descritor novo ou alterado pede reinício. No modo MCP isso é natural, porque a aplicação cliente inicia o processo.

## Projeto interno

- `descritores.py`: carrega, valida e busca. É o núcleo, sem HTTP nem MCP.
- `rotas.py`: as rotas HTTP, sobre o núcleo. O nome evita confusão com o módulo `http` da biblioteca padrão.
- `servidor_mcp.py`: o laço de stdio e o despacho dos métodos, sobre o mesmo núcleo.
- `__main__.py`: escolhe o modo.
- No Windows, o stdio é lido e escrito em modo binário, com UTF-8 e `\n`, para que a quebra de linha não vire `\r\n`.
- Todo arquivo é lido com `encoding="utf-8-sig"`. As respostas HTTP saem em UTF-8, com os acentos do descritor.
- O modo HTTP segue as convenções de processo de `docs/ARQUITETURA.md`, seção 7.7. O modo MCP não abre porta e não escreve a linha de anúncio.
- Meta de tamanho: até 400 linhas. É o maior bloco, por ter duas portas de entrada. O tamanho real é de 467 linhas não vazias. O plano era tirar primeiro o filtro por `forma`, mas ele já está nos contratos HTTP e MCP: a remoção seria mudança incompatível para poupar poucas linhas. Ele fica, e o excesso também.

## Como falha

O catálogo concentra risco de um tipo particular: ele não está no caminho de nenhuma mensagem. Fora do ar, nenhum produto para. O que para é a descoberta.

| Falha | Efeito | Isolamento | O que o consumidor faz |
| :---- | :---- | :---- | :---- |
| Processo HTTP fora do ar | Ninguém consulta o catálogo | Nenhum bloco depende dele em tempo de execução | Lê o `bloco.json` e a pasta `contrato/` direto no repositório, que são a fonte do catálogo |
| Um descritor malformado ou incompleto | Aquele bloco some das respostas | O descritor é recusado sozinho; os outros continuam servidos. `/saude` passa a `degradado` e lista o arquivo e o motivo | O time responsável pelo bloco corrige o descritor |
| Nenhuma raiz legível | Catálogo vazio | O processo sobe, responde `indisponivel` em `/saude` e lista vazia nas buscas | Corrige `CATALOGO_RAIZES` |
| Arquivo de contrato ausente ou que não é um objeto JSON válido | `obter_contrato` e a rota de contrato falham para aquele contrato | Erro 404 no HTTP e erro de execução no MCP; o resto responde | Avisa o time responsável |
| Processo MCP encerrado | O agente perde as ferramentas | O protocolo não tem sessão: a aplicação cliente reinicia o processo e repete o pedido | Nada |
| Catálogo desatualizado | O agente recebe descritor antigo | O risco é de informação errada, e não de queda. A versão no descritor permite conferir | Confere a versão contra o `/saude` do bloco |

O risco que mais importa é o último. Um agente que confia num descritor errado configura errado, com segurança. Por isso o descritor mora na pasta do bloco, é revisado junto com o código, e o `verificador` confere que os caminhos citados existem.

## Critérios de aceite

Valem também os critérios comuns `C1` a `C6` de `docs/ARQUITETURA.md`, seção 7.10, para o modo HTTP.

Núcleo e HTTP:

1. Com duas raízes contendo três blocos válidos, `GET /v1/blocos` devolve os três, em ordem de nome, com os seis campos do resumo.
2. `GET /v1/blocos?forma=servico-de-rede` devolve só os blocos dessa forma; forma fora da lista, ou vazia, responde 422.
3. `GET /v1/blocos?busca=reentrega` encontra o bloco que traz a palavra em `palavras_chave`; a busca por `IDEMPOTÊNCIA` e por `idempotencia` devolve o mesmo resultado; `duplic` encontra o bloco que traz `duplicidade`.
4. Busca com dois termos ordena primeiro quem casa com os dois; bloco sem nenhum termo casado fica fora.
5. Termos com menos de três caracteres e os da lista de descarte não contam; busca só com eles devolve todos os blocos.
6. `GET /v1/blocos/{nome}` devolve o descritor como está no arquivo, com os acentos; nome inexistente responde 404 em `application/problem+json`.
7. `GET /v1/blocos/{nome}/contratos/{contrato}` devolve o conteúdo do arquivo; um bloco com dois contratos do mesmo `tipo` serve cada um pelo próprio nome; nome de contrato que o bloco não declara, ou arquivo ausente, responde 404.
8. Caminho de contrato que aponta para fora da pasta do bloco é recusado: o descritor é rejeitado na carga.
9. Descritor que não é JSON, inclusive por trazer `NaN` ou infinito, sem campo obrigatório, com `forma` inválida ou com nome de contrato repetido fica fora das respostas; `/saude` responde 200 com `degradado` e lista arquivo e motivo.
10. A lista de campos obrigatórios vem de `contrato/bloco.schema.json`: um descritor sem um campo dessa lista é recusado, qualquer que seja o campo.
11. Dois descritores com o mesmo `nome`: o segundo é recusado e aparece em `/saude`.
12. Sem nenhum descritor válido, `/saude` responde 503 com `indisponivel` e `pronto` verdadeiro, e `GET /v1/blocos` responde 200 com lista vazia.

MCP, revisão 2026-07-28:

13. `server/discover` com `_meta` válido devolve `resultType` `complete`, `supportedVersions` igual a `["2026-07-28", "2025-11-25"]`, `capabilities.tools`, `instructions`, `ttlMs` maior ou igual a zero, `cacheScope` e `serverInfo` em `_meta`.
14. `tools/list` devolve as três ferramentas, sempre na mesma ordem, cada uma com `name`, `description`, `inputSchema` e `outputSchema`, e a lista é igual ao campo `tools` de `contrato/mcp.json`.
15. `tools/call` de `buscar_blocos` devolve `structuredContent` com a mesma lista do HTTP e um bloco de texto com o mesmo JSON.
16. `tools/call` de `descrever_bloco` com nome inexistente devolve resultado com `isError` verdadeiro e texto que sugere `buscar_blocos`.
17. `tools/call` de `obter_contrato` devolve o contrato pelo nome; nome de contrato inexistente devolve `isError` verdadeiro e texto que lista os nomes que o bloco declara.
18. `tools/call` de ferramenta inexistente devolve erro `-32602`; argumento obrigatório ausente devolve resultado com `isError` verdadeiro.
19. Pedido sem `io.modelcontextprotocol/protocolVersion` ou sem `io.modelcontextprotocol/clientCapabilities` devolve erro `-32602`.
20. Pedido com versão `1900-01-01` devolve erro `-32022`, com `data.supported` igual à lista do critério 13 e `data.requested`.
21. Método inexistente devolve `-32601`; linha que não é JSON devolve `-32700` sem `id`, e o processo continua atendendo a linha seguinte.
22. Notificação não gera nenhuma saída.
23. Cada resposta ocupa exatamente uma linha terminada em `\n`, sem `\r`, em UTF-8, e nada além de mensagens JSON-RPC sai no stdout, mesmo quando há descritor recusado.
24. Dois pedidos na mesma execução, o segundo sem relação com o primeiro, são atendidos de forma independente: o segundo também precisa trazer `_meta`.
25. Com o stdin fechado, o processo termina com código 0.

MCP, compatibilidade com a revisão 2025-11-25:

26. `initialize` com `protocolVersion` `2025-11-25` devolve `protocolVersion` `2025-11-25`, `capabilities.tools` e `serverInfo`; com outra versão, devolve `2025-11-25`.
27. Depois de `initialize`, `tools/list` e `tools/call` sem `_meta` são atendidos, e `ping` devolve resultado vazio.
28. Sem `initialize`, `tools/list` sem `_meta` devolve `-32602`.

Integração, fora dos testes da pasta: com os cinco blocos do repositório carregados, a busca por cada frase do cenário encontra o bloco esperado. As frases e o bloco esperado: `consumir mensagens de tópicos` e `converter para o domínio`, `ingestao`; `evitar duplicidade`, `idempotencia`; `enviar para o tópico contábil` e `saída analítica`, `distribuidor`; `template de comunicação por sms`, `comunicacao`. Quem confere é quem implementa `desafio/`, e o resultado vai para o README da raiz.

Não testado neste projeto: a conexão com uma aplicação cliente real. Os critérios 13 a 28 são testados com um cliente escrito no próprio teste, que inicia o processo e troca linhas com ele.
