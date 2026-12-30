# Arquitetura do repositório

Este repositório acompanha o livro "Acelerando a Inovação: A Estratégia de Building Blocks". Ele traz cinco building blocks pequenos, três ferramentas de desenvolvimento e o esqueleto de um produto que o leitor completa. O cenário do produto é hipotético.

Este documento é o projeto. Ele foi escrito antes do código e ajustado depois, para acompanhar o que foi construído. O que foi rodado em cada pasta, com data e versão, fica no README de cada pasta, escrito por quem implementou.

Cada bloco é implementado por quem lê só a própria pasta e os documentos de `docs/`. Por isso, tudo o que dois blocos precisam entender do mesmo jeito está aqui, e não na ESPEC de um deles. Documentos de `docs/`:

| Documento | O que fixa |
| :---- | :---- |
| `ARQUITETURA.md` | blocos, convenções comuns e critérios comuns |
| `CONTRATO-DO-TRANSPORTE.md` | como os blocos trocam eventos |
| `EVENTOS-DO-DESAFIO.md` e `eventos/` | o formato de `data` dos dois eventos do produto do desafio |
| `DESENHO-DO-DESAFIO.md` | o produto que o leitor completa |
| `AMBIENTE-DE-CONSTRUCAO.md` | o que há na máquina de construção e como chamar |

## 1. Visão

A tese que o repositório demonstra é a do livro: num produto novo, quase tudo o que cerca a regra de negócio é capacidade transversal, e capacidade transversal pode chegar pronta, governada e catalogada. Quem constrói o produto, pessoa ou agente de IA, consulta o catálogo, configura os blocos e escreve só a decisão de negócio.

Building block, aqui, é o da definição do livro (ADR-01): uma capacidade de negócio ou transversal que nasce para reuso e baixo acoplamento, empacotada, versionada, governada como produto interno e consumida por contrato explícito, sem acoplamento de código em tempo de compilação. É implantado de forma independente e projetado para ser portável. Opera como serviço de rede, como capacidade orientada a eventos ou como componente acoplado em tempo de execução.

Três consequências valem para todo o repositório:

1. Nenhum bloco importa código de outro bloco nem de pasta comum. Não existe pasta `comum/`, `lib/` ou `shared/`. Um utilitário pequeno repetido em dois blocos é aceito e preferido a uma biblioteca compartilhada.
2. Cada bloco é um processo próprio, com pasta, versão, contrato, testes, descritor e README próprios. Um bloco só conhece outro pelo contrato, em tempo de execução.
3. Todo bloco compartilhado concentra risco em tempo de execução (ADR-02). Cada ESPEC e cada README dizem como o bloco falha, como a falha fica isolada e o que o consumidor faz quando ele está indisponível.

## 2. O fluxo do desafio

O produto recebe pedidos de análise por vários tópicos, decide aceitar ou recusar cada um e avisa a contabilidade, a área analítica e a pessoa interessada. A decisão é a única parte de negócio.

```
 topicos de entrada (N)          cada um com seu formato de data
   pedidos.canal-a  ─┐
   pedidos.canal-b  ─┼──────────────┐
   pedidos.canal-n  ─┘              │ le, com confirmacao e reentrega
                                    ▼
                         ┌──────────────────────┐   reserva da chave   ┌──────────────┐
                         │  INGESTAO            │ ───────────────────► │ IDEMPOTENCIA │
                         │  converte para o     │ ◄─────────────────── │ (servico de  │
                         │  dominio, carimba    │   nova / concluida   │  rede)       │
                         │  controle e rastro   │                      └──────────────┘
                         └──────────┬───────────┘
              evento canonico, HTTP │  ▲ resposta: a decisao
                                    ▼  │
                         ┌──────────────────────┐
                         │  PRODUTO DO DESAFIO  │   decidir(pedido) -> aceito | recusado
                         │  (o leitor escreve)  │   unica parte de negocio
                         └──────────────────────┘
                                    │ a ingestao publica a resposta
                                    ▼
                         topico  analises.decididas
                          │                      │
                          ▼                      ▼
              ┌──────────────────┐     ┌──────────────────────┐
              │  DISTRIBUIDOR    │     │  COMUNICACAO         │
              │  projeta e envia │     │  escolhe o modelo,   │
              │  a N destinos    │     │  preenche por canal  │
              └───┬──────────┬───┘     └──────────┬───────────┘
                  ▼          ▼                    ▼
        contabil.lancamentos  analitico.saida   comunicacoes.envios
                                                (sms, whatsapp, email)

 CATALOGO: descreve todos os blocos acima para pessoas (HTTP) e para agentes de IA (MCP).
 TRANSPORTE LOCAL: os topicos do desenho, nesta maquina. Ferramenta, nao bloco.
```

Etapa por etapa:

| Etapa do fluxo | Quem faz | Como |
| :---- | :---- | :---- |
| Consumir mensagens de N tópicos | `ingestao` | uma entrada por tópico, na configuração |
| Publicar a decisão | `ingestao` | publica a resposta do produto no tópico de saída |
| Converter para o domínio | `ingestao` | mapa declarativo por entrada |
| Enriquecer com controle interno e monitoramento | `ingestao` | carimbo técnico no envelope do evento |
| Não processar a mesma mensagem duas vezes | `idempotencia` | chamada pela `ingestao`, opcional |
| Processar, aceitando ou recusando | o produto | função escrita pelo leitor |
| Enviar para o tópico contábil | `distribuidor` | um destino na configuração |
| Enviar para o tópico de saída analítica | `distribuidor` | outro destino na configuração |
| Enriquecer com o modelo de comunicação | `comunicacao` | regra, modelo e canal |
| Enviar para o tópico que distribui comunicações | `comunicacao` | um evento por canal |
| Descobrir que tudo isso já existe | `catalogo` | HTTP e MCP |

Toda mensagem, em todo tópico, já chega no envelope CloudEvents, inclusive nos tópicos de entrada. O que varia de uma origem para outra é o formato de `data`. Converter envelope de outro padrão não está no escopo.

## 3. Os blocos

| Bloco | Forma (ADR-01) | Propósito, em uma frase | Terraform | Porta padrão |
| :---- | :---- | :---- | :---- | :---- |
| `catalogo` | serviço de rede | Guarda o descritor de cada bloco e o expõe para pessoas por HTTP e para agentes de IA por MCP. | não | 8100 |
| `ingestao` | componente acoplado em tempo de execução | Roda ao lado do produto, lê N tópicos, entrega ao produto um evento canônico e rastreável e publica a resposta dele. | sim | 8110 (só saúde) |
| `idempotencia` | serviço de rede | Diz se uma chave já foi processada, para que a reentrega não vire efeito duplicado. | sim | 8120 |
| `distribuidor` | capacidade orientada a eventos | Lê um tópico e publica uma projeção de cada evento em N tópicos de destino. | não | 8130 (só saúde) |
| `comunicacao` | capacidade orientada a eventos | Escolhe o modelo de mensagem pela regra, preenche por canal e publica o pedido de envio. | não | 8140 (só saúde) |

Ferramentas, que não são blocos:

| Ferramenta | Para quê | Porta padrão |
| :---- | :---- | :---- |
| `transporte-local` | Tópicos sobre HTTP com SQLite, para desenvolver sem broker. Cumpre `docs/CONTRATO-DO-TRANSPORTE.md`. | 8090 |
| `verificador` | Confere, de forma determinística, que cada bloco obedece às convenções deste documento, inclusive a proibição de importar código de fora da própria pasta. | não tem |
| `ponte-de-transporte` | Cumpre o mesmo contrato sobre tópico e filas de um emulador local, no lugar do `transporte-local`. É a única peça com dependência externa. | 8090 |

O produto do desafio fica em `desafio/` e usa a porta 8200. Ele não é bloco: é o consumidor.

### Por que estas formas

- A `ingestao` é a única que roda acoplada ao produto. Ela existe uma vez por produto, sobe e desce com ele e fala com ele por HTTP em `localhost`. Trocar a versão dela não exige recompilar o produto; exige reiniciar o par, o que o ADR-01 admite.
- A `idempotencia` e o `catalogo` são instâncias compartilhadas por vários consumidores. São os dois pontos em que o risco se concentra, e as ESPEC tratam disso com mais cuidado.
- O `distribuidor` e a `comunicacao` não têm quem os chame. Eles reagem a eventos, e a falha deles atrasa a saída sem derrubar a decisão.

## 4. O que ficou de fora, e por quê

Cada etapa do fluxo passou pela mesma pergunta: isto merece ser um bloco, com dono, versão, contrato e operação, ou é configuração de um bloco que já existe? O preço de um bloco a mais é um processo a mais para operar, um contrato a mais para versionar e um ponto a mais onde o risco se concentra. O que segue não virou bloco.

| O que poderia ser um bloco | Decisão | Motivo |
| :---- | :---- | :---- |
| Conversor para o domínio, como serviço | configuração da `ingestao` e do `distribuidor` | A conversão é uma função pura sobre um mapa declarativo. Como serviço, ela acrescentaria uma chamada de rede por mensagem e um ponto único de falha, sem guardar estado nem regra que precise de dono central. O mapa pertence a quem consome. O preço aceito: o interpretador do mapa, de poucas dezenas de linhas, está repetido em dois blocos. |
| Enriquecedor técnico, como bloco à parte | parte da `ingestao` | O carimbo de controle e rastro só faz sentido no instante em que a mensagem entra. Separá-lo criaria um tópico intermediário e um processo que nunca seria usado sozinho. |
| Publicador contábil e publicador analítico, um bloco para cada | dois destinos na configuração do `distribuidor` | A diferença entre os dois é o tópico e a projeção. Dois blocos seriam o mesmo código com dois nomes. |
| Despachante de SMS, WhatsApp e e-mail | fora do repositório | O fluxo pedido termina no tópico que distribui comunicações. O envio real depende de provedor externo e de credencial, e não poderia ser testado aqui. |
| Registro de esquemas | o `catalogo` guarda o contrato de cada bloco | Um registro com compatibilidade de versões é um produto inteiro. Para cinco blocos, o arquivo de contrato versionado junto do bloco basta. |
| Servidor de configuração | arquivo JSON e variável de ambiente | Configuração central é mais um serviço em tempo de execução do qual todos dependem. Nada no desafio pede troca de configuração sem reinício. |
| Bloco de observabilidade | convenção comum: `/saude` e log em JSON no stderr | Coletar e guardar métrica é trabalho de plataforma, não cabe em poucas centenas de linhas e arrastaria dependência externa. |
| Trilha de auditoria | fora | Seria útil num fluxo regulado, mas o pedido não a lista. Os tópicos de saída já carregam o rastro de cada decisão. |
| Biblioteca comum de transporte, mapa e log | repetição do código em cada bloco | Biblioteca compartilhada acopla em tempo de compilação e não é building block (ADR-01). Com ela, mudar o cliente do transporte obrigaria a reconstruir todos os blocos juntos. |
| Adaptador de broker real | só como ferramenta, contra emulador | A máquina tem um emulador de fila gerenciada (`docs/AMBIENTE-DE-CONSTRUCAO.md`), e não um broker real. Falar com ele pede o kit do provedor, que é dependência externa e fere a decisão 1. Por isso a `ponte-de-transporte` é ferramenta de demonstração, com a exceção registrada no `EXCECAO.md` dela, e só fala com o emulador. Ela mostra que o contrato cabe em tópico e filas; não prova o comportamento no provedor real. |
| Autenticação entre blocos | fora | Tudo escuta em `127.0.0.1` por padrão. Em ambiente compartilhado, a autenticação viria da plataforma. O README de cada bloco repete este aviso. |
| Template de projeto para criar bloco novo | fora | Template vira código do projeto na criação e perde a ligação com a origem (ADR-01). A convenção está neste documento e o `verificador` a cobra. |

A `idempotencia` passou pela mesma pergunta e ficou como bloco. O registro de chaves é estado compartilhado entre instâncias e entre produtos, com regra de expiração e com decisão explícita sobre o que fazer quando ele cai. Dentro da `ingestao`, esse estado ficaria preso a uma instância.

## 5. Terraform: quem tem e quem não tem

Dois blocos trazem módulo Terraform, na pasta `terraform/` de cada um. O módulo provisiona o que o bloco precisa fora do modo local. Depender de um provedor de nuvem é a exceção do ADR-01, e cada módulo a registra em `terraform/EXCECAO.md`, com o motivo e o custo de saída. O descritor do bloco repete o registro no campo `portabilidade`.

| Bloco | O que o módulo provisiona | Motivo da exceção | Custo de saída |
| :---- | :---- | :---- | :---- |
| `ingestao` | Para cada tópico de entrada já existente, uma fila de assinatura com tempo de visibilidade, limite de entregas e fila de mensagens mortas. | Fila gerenciada com reentrega e mensagens mortas é serviço que quase nenhum time opera por conta própria. | Um adaptador novo para as operações do contrato do transporte e um módulo novo. Não há dado a migrar além de esvaziar as filas. |
| `idempotencia` | Uma tabela de chave e valor com expiração nativa por registro. | Expiração nativa e escrita condicional dispensam rotina de limpeza e servidor de banco. | Reescrever a classe de armazenamento, que fica atrás de uma interface de quatro operações. As chaves expiram sozinhas, então a troca pode ser feita sem migração, com os dois armazenamentos em paralelo por um período igual à maior validade. |

Cada módulo traz uma pasta `terraform/exemplo/`, com uma configuração raiz mínima que cria o que o módulo supõe já existir, chama o módulo e mostra as saídas. É ela que se aplica no emulador.

Limites que precisam ficar claros:

- O provedor escolhido é um dos grandes provedores de nuvem pública. O nome dele aparece só onde o Terraform e a linha de comando exigem, no registro da exceção e em `docs/AMBIENTE-DE-CONSTRUCAO.md`.
- O Terraform está instalado nesta máquina, fora do PATH, e há um emulador local do provedor de pé. O caminho dos binários e os comandos estão em `docs/AMBIENTE-DE-CONSTRUCAO.md`. Nenhum README afirma que a máquina não tem Terraform.
- Critério de aceite dos dois módulos: `validate` sem erro; `apply` de `terraform/exemplo/` no emulador; conferência dos recursos criados pela linha de comando do provedor; `destroy` no fim. O README registra os comandos, a data e o resultado de cada passo. "Não testado" só cabe se o emulador não subir nem depois de `podman start localstack-aws`, e nesse caso o README traz o erro exato.
- O `apply` no emulador prova que os recursos são criados e ligados entre si. Não prova permissão, custo nem comportamento de produção: o emulador não cobra política de acesso. O README diz isso com estas palavras.
- Nenhum módulo é aplicado em conta real de nuvem. Não há conta neste trabalho.
- O código que usaria essa infraestrutura, isto é, o adaptador para as filas do módulo e o armazenamento em nuvem, não está escrito. A `ponte-de-transporte` cria os próprios recursos no emulador e não usa os do módulo. O módulo mostra o que o bloco precisa fora do modo local. Ele não torna o bloco pronto para a nuvem, e nenhuma linha do bloco usa o que ele cria. O README de cada um dos dois blocos abre a seção de Terraform com essa frase, sem rodeio.

Os outros três não têm módulo:

- `catalogo`: lê arquivos de descritor e não guarda estado. Não há o que provisionar além de onde rodar o processo, e isso é escolha da plataforma de cada leitor.
- `distribuidor` e `comunicacao`: precisam de uma assinatura no tópico de origem e de permissão de publicar nos destinos. Esses tópicos pertencem a quem os consome. Um módulo aqui criaria recurso de outro dono.

## 6. Decisões de engenharia

| Nº | Decisão | Consequência |
| :---- | :---- | :---- |
| 1 | Python 3.11 ou mais novo, só com a biblioteca padrão. | Nenhum `pip install`, salvo o `boto3` da `ponte-de-transporte`, exceção registrada no `EXCECAO.md` dela e desnecessária para o desafio. HTTP com `http.server` e `urllib`, armazenamento com `sqlite3`, testes com `unittest`. O `python` desta máquina é o 3.15; a versão mínima só é afirmada no README depois de os testes passarem também com `py -3.11` (seção 7.8). Nada de sintaxe ou módulo que só exista a partir da 3.12. |
| 2 | Transporte local no lugar de broker. | Os blocos falam com o transporte por um contrato HTTP. O transporte é ferramenta de desenvolvimento. |
| 3 | Contratos em especificação aberta. | OpenAPI 3.1 para API, AsyncAPI 3.0 para evento, CloudEvents 1.0 em JSON para o envelope, JSON Schema 2020-12 para configuração e descritor, MCP na revisão 2026-07-28 para agentes. |
| 4 | Escopo enxuto. | Cada bloco faz uma coisa. Se o código de produção passa de umas 400 linhas, o escopo está grande e a ESPEC é revista antes de o código crescer. |
| 5 | Código limpo, em português. | Identificador, comentário e documentação em português. Nome de arquivo, pasta e identificador sem acento. |
| 6 | TDD. | O teste nasce antes do código de produção. Cada critério de aceite da ESPEC vira ao menos um teste, e o nome do teste cita o número do critério. |
| 7 | Windows em primeiro lugar. | Todo comando documentado roda em PowerShell e em bash, com `python`. Nenhum caminho fixo. Porta sempre configurável. |
| 8 | Nada de segredo ou dado pessoal real. | Os exemplos usam dado inventado e os domínios reservados para exemplo. |
| 9 | Validação sem biblioteca. | Não há validador de JSON Schema na biblioteca padrão. Cada bloco valida a própria configuração com código escrito à mão, e o arquivo de esquema é o contrato legível. A conformidade do código com o esquema é coberta por teste, e não por validador genérico. |
| 10 | Texto sempre em UTF-8, declarado. | Todo `open()` de texto passa `encoding`: `utf-8-sig` para ler, que aceita arquivo com ou sem marca de ordem de bytes, e `utf-8` para escrever. Corpo HTTP é codificado e decodificado como UTF-8 de forma explícita. Nenhum código depende da codificação padrão do sistema, que muda entre a 3.11 e a 3.15 no Windows. |
| 11 | Toda duração é número, em segundos. | Campos terminados em `_segundos` aceitam fração, na configuração e no contrato do transporte. Os testes usam frações de segundo. |

## 7. Convenções comuns a todos os blocos

### 7.1 Estrutura de pastas

```
livro-building-blocks/
  README.md                     dono: quem implementa desafio/ (secao 7.11)
  testar.py                     dono: quem implementa desafio/ (secao 7.11)
  test_testar.py                testes do testar.py
  docs/
    ARQUITETURA.md
    CONTRATO-DO-TRANSPORTE.md
    EVENTOS-DO-DESAFIO.md
    eventos/                    esquema de data dos dois eventos do produto
    DESENHO-DO-DESAFIO.md
    AMBIENTE-DE-CONSTRUCAO.md
  blocos/
    <nome>/
      bloco.json                descritor, lido pelo catalogo
      ESPEC.md                  o que faz, o que nao faz, contrato, falha, criterios de aceite
      README.md                 como rodar, exemplos de uso, o que foi testado
      CHANGELOG.md
      contrato/                 openapi.json, asyncapi.json, configuracao.schema.json
      <nome>/                   pacote Python do bloco, com __init__.py e __main__.py
      testes/                   unittest; pacote, com __init__.py vazio
      exemplos/                 configuracao.json e eventos de exemplo
      terraform/                so em ingestao e idempotencia; com EXCECAO.md e exemplo/
  ferramentas/
    transporte-local/           mesma estrutura, sem bloco.json; pacote transporte_local
    verificador/                mesma estrutura, sem bloco.json; pacote verificador
    ponte-de-transporte/        mesma estrutura, sem bloco.json nem contrato/; com EXCECAO.md e requirements.txt; pacote ponte_de_transporte
  executar/                     sobe o desafio inteiro: subir.py, publicar_exemplos.py e ambiente.py, a parte importavel
  desafio/                      o produto que o leitor completa; ver DESENHO-DO-DESAFIO.md
    esqueleto/                  produto/, com a funcao por escrever, e configuracao/ completa
    solucao-de-referencia/      uma resposta, com os testes dela
    exemplos/                   eventos de entrada
    aceite/                     a prova de ponta a ponta
    testes/
```

O nome da pasta do bloco é uma palavra só, em minúsculas e sem acento, e é igual ao nome do pacote Python.

A pasta `testes/` é um pacote Python: tem `__init__.py`, vazio. O comando `python -m unittest discover -s testes -t .` exige isso, e é ele que permite a um teste importar um substituto escrito em outro arquivo da mesma pasta, como `from testes.transporte_falso import TransporteFalso`.

### 7.2 Descritor `bloco.json`

O descritor é o que o catálogo guarda. O esquema está em `blocos/catalogo/contrato/bloco.schema.json`. Exemplo completo:

```json
{
  "esquema": "bloco/1",
  "nome": "idempotencia",
  "titulo": "Idempotência",
  "versao": "1.0.1",
  "estado": "estavel",
  "proposito": "Diz se uma chave já foi processada, para que a reentrega não vire efeito duplicado.",
  "forma": "servico-de-rede",
  "time_responsavel": { "nome": "Time de exemplo", "contato": "time-exemplo@example.com" },
  "palavras_chave": ["duplicidade", "duplicada", "duplicado", "reentrega", "repetição", "chave", "idempotente", "exatamente uma vez", "deduplicar"],
  "quando_usar": "Quando a mesma mensagem pode chegar mais de uma vez e o efeito não pode se repetir.",
  "quando_nao_usar": "Quando a operação já é idempotente por natureza.",
  "contratos": [ { "nome": "api", "tipo": "openapi", "caminho": "contrato/openapi.json" } ],
  "configuracao": {
    "esquema": null,
    "variaveis_de_ambiente": ["IDEMPOTENCIA_PORTA", "IDEMPOTENCIA_HOST", "IDEMPOTENCIA_DADOS"]
  },
  "como_rodar": "python -m idempotencia",
  "saude": "/saude",
  "usa": [],
  "como_falha": {
    "modos": ["processo fora do ar", "armazenamento indisponível"],
    "isolamento": "Não chama nenhum outro bloco. A falha não se propaga além de quem o consulta.",
    "consumidor_faz": "Escolhe, na própria configuração, entre recusar a mensagem até o bloco voltar ou seguir sem a verificação e marcar o evento."
  },
  "portabilidade": {
    "modo_local_depende_de_provedor": false,
    "excecao": {
      "provedor": "o provedor de nuvem do módulo em terraform/",
      "motivo": "Expiração nativa e escrita condicional dispensam rotina de limpeza e servidor de banco.",
      "custo_de_saida": "Reescrever a classe de armazenamento, atrás de uma interface de quatro operações. Sem migração de dados: as chaves expiram sozinhas."
    }
  },
  "infraestrutura": { "terraform": "terraform" }
}
```

Regras:

- `forma` aceita `servico-de-rede`, `capacidade-orientada-a-eventos` e `componente-acoplado-em-tempo-de-execucao`.
- `estado` aceita `experimental`, `estavel` e `descontinuado`.
- `versao` segue o versionamento semântico. Mudança que quebra o contrato sobe o primeiro número.
- `contratos` traz, para cada arquivo, `nome`, `tipo` e `caminho`. O `nome` é único dentro do bloco, em minúsculas e hífen, e é por ele que o catálogo serve o arquivo. Um bloco pode ter dois contratos do mesmo `tipo`.
- `usa` lista os blocos que este chama em tempo de execução. Lista vazia é o caso comum.
- `portabilidade.excecao` é nula no bloco sem módulo Terraform. No bloco com módulo, traz `provedor`, `motivo` e `custo_de_saida`. Só o modo que usa o módulo depende de provedor; o modo local não depende, e `modo_local_depende_de_provedor` é sempre falso neste repositório.
- O descritor não nomeia camadas de risco. No livro, os nomes e os critérios dessas camadas dependem de confirmação do autor (ADR-02). O campo `como_falha` descreve o risco em texto.
- `time_responsavel` usa nome e contato fictícios.
- O arquivo é UTF-8 e traz os acentos no texto.

O que cada descritor traz, fixado aqui para que os cinco fiquem coerentes e a busca do catálogo encontre cada bloco pelas palavras do cenário. `proposito` é a frase da tabela da seção 3. As listas abaixo são o mínimo de `palavras_chave`; cada bloco pode acrescentar outras.

| Bloco | `contratos` (`nome`: `tipo`, arquivo em `contrato/`) | `usa` | `palavras_chave` mínimas |
| :---- | :---- | :---- | :---- |
| `catalogo` | `api`: `openapi`, `openapi.json`; `descritor`: `json-schema`, `bloco.schema.json`; `mcp`: `mcp`, `mcp.json` | vazio | catálogo, descoberta, descobrir, descritor, contrato, mcp, agente de ia, blocos |
| `ingestao` | `eventos`: `asyncapi`, `asyncapi.json`; `destino`: `openapi`, `destino.openapi.json`; `configuracao`: `json-schema`, `configuracao.schema.json` | `idempotencia` | consumir tópicos, ler mensagens, tópico, tópicos, mensagem, mensagens, converter, conversão, formato, domínio, enriquecer, enriquecimento, controle interno, monitoramento, rastreabilidade, correlação, evento canônico, entrada |
| `idempotencia` | `api`: `openapi`, `openapi.json` | vazio | as do exemplo acima |
| `distribuidor` | `eventos`: `asyncapi`, `asyncapi.json`; `configuracao`: `json-schema`, `configuracao.schema.json` | vazio | distribuir, distribuição, enviar, publicar, vários tópicos, destinos, projeção, contábil, contabilidade, analítico, analítica, saída, roteamento |
| `comunicacao` | `eventos`: `asyncapi`, `asyncapi.json`; `configuracao`: `json-schema`, `configuracao.schema.json` | vazio | comunicação, comunicações, template, modelo de mensagem, notificação, aviso, sms, whatsapp, email, e-mail, canal, texto |

### 7.3 Envelope de evento

Todo evento, em todo tópico, é um CloudEvents 1.0 em JSON, no modo estruturado, com `Content-Type: application/cloudevents+json`.

```json
{
  "specversion": "1.0",
  "id": "f6b841f3-54cd-58ff-81f4-d914a5af57f5",
  "source": "urn:bloco:ingestao:produto-exemplo",
  "type": "exemplo.analise.solicitada.v1",
  "time": "2030-01-15T12:00:00Z",
  "subject": "pedido-0001",
  "datacontenttype": "application/json",
  "correlacao": "e88328ac-f55f-5a3e-a649-69c9c54f9c3c",
  "traceparent": "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01",
  "origemtopico": "pedidos.canal-a",
  "origemid": "a-778",
  "recebidoem": "2030-01-15T12:00:00Z",
  "entregas": 1,
  "data": { "identificador": "pedido-0001", "valor_centavos": 12500 }
}
```

Regras gerais:

- Obrigatórios: `specversion`, `id`, `source` e `type`. Os blocos sempre preenchem também `time` e `datacontenttype`, este com `application/json`.
- `time` e os demais instantes são UTC, no formato `AAAA-MM-DDTHH:MM:SSZ`.
- `type` é `exemplo.<assunto>.<fato no particípio>.v<N>`. O número é a versão do formato de `data`.
- `source` de evento emitido por bloco é `urn:bloco:<nome>:<assinatura>`.
- Atributo de extensão tem só letras minúsculas e dígitos, como manda o CloudEvents. As extensões comuns são `correlacao`, `traceparent`, `origemtopico`, `origemid`, `recebidoem`, `entregas` e `duplicidadeverificada`.
- A entrega é de ao menos uma vez. Nenhum bloco promete exatamente uma vez.

Evento derivado é o que um bloco emite a partir de um evento que leu. Os três blocos que derivam eventos seguem a mesma tabela:

| Atributo do derivado | Valor |
| :---- | :---- |
| `specversion`, `datacontenttype` | `1.0` e `application/json` |
| `id` | determinístico, pela fórmula abaixo |
| `source` | `urn:bloco:<nome do bloco>:<assinatura>` |
| `type` | o configurado |
| `time` | o instante em que o derivado foi montado |
| `subject` | o da origem, se ela tem; senão, ausente |
| `correlacao` | a da origem, sem mudança; se a origem não tem, o identificador determinístico de papel `correlacao` |
| `traceparent` | o rastro da origem com novo trecho; se a origem não tem ou o valor é inválido, um rastro novo |
| `origemtopico`, `origemid` | o tópico e o `id` da mensagem de tópico de que o evento deriva |
| `duplicidadeverificada` | copiado da origem, se ela tem; senão, ausente. O evento canônico da `ingestao` não o copia: ali o atributo fala da verificação da própria `ingestao`, e só aparece, com valor falso, quando ela seguiu sem a `idempotencia` |
| `recebidoem`, `entregas` | só no evento canônico que a `ingestao` entrega ao produto; não são copiados para derivados |

O evento de saída da `ingestao` deriva do canônico, que nunca passou por tópico. Por isso o `origemtopico` e o `origemid` dele são os do canônico, isto é, os da mensagem de entrada.

Identificador determinístico. A mesma entrada reprocessada gera o mesmo `id`, e o consumidor pode descartar a repetição. A fórmula é uma só, e cada bloco a repete no próprio código:

```python
import json, uuid

def identificador(papel, source_origem, id_origem, *extras):
    nome = json.dumps([papel, source_origem, id_origem, *extras], ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, nome))
```

| Quem | `papel` | `extras` |
| :---- | :---- | :---- |
| `ingestao`, evento canônico | `canonico` | a assinatura e o tópico de entrada |
| `ingestao`, evento de saída | `saida` | nenhum; `source_origem` e `id_origem` são os do canônico |
| `distribuidor` | `projecao` | o nome do destino |
| `comunicacao` | `comunicacao` | o nome do modelo e o canal |
| qualquer um, quando a origem não traz `correlacao` | `correlacao` | nenhum |

Valores de conferência, calculados com Python 3.15 em 29 de dezembro de 2026. O teste de cada bloco confere o que lhe cabe:

| Chamada | Resultado |
| :---- | :---- |
| `identificador("canonico", "urn:sistema:canal-a", "a-778", "produto-exemplo", "pedidos.canal-a")` | `f6b841f3-54cd-58ff-81f4-d914a5af57f5` |
| `identificador("correlacao", "urn:sistema:canal-a", "a-778")` | `e88328ac-f55f-5a3e-a649-69c9c54f9c3c` |
| `identificador("saida", "urn:bloco:ingestao:produto-exemplo", "f6b841f3-54cd-58ff-81f4-d914a5af57f5")` | `dde4ab37-1000-5804-8f09-54bc21b380cb` |
| `identificador("projecao", "urn:bloco:ingestao:produto-exemplo", "dde4ab37-1000-5804-8f09-54bc21b380cb", "contabil")` | `b8ce8779-4660-5c0f-8807-7b700524c01d` |
| `identificador("comunicacao", "urn:bloco:ingestao:produto-exemplo", "dde4ab37-1000-5804-8f09-54bc21b380cb", "analise-aceita", "email")` | `ca886d16-9343-5ef9-a6d4-220f7e8a8a95` |

Rastro. `traceparent` segue o W3C Trace Context: `00-<32 hexadecimais>-<16 hexadecimais>-<2 hexadecimais>`, em minúsculas, com identificador de rastro e de trecho diferentes de zero. É válido o valor que casa com `^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$` e não tem identificador zerado. Quem deriva mantém o identificador do rastro e os dois últimos dígitos e sorteia um novo trecho. Rastro novo sorteia os dois identificadores e termina em `01`. O trecho é o único valor não determinístico do envelope, além de `time`.

Caminho. Configuração e modelo apontam para um valor do evento com a mesma notação nos três blocos: `$.a.b` lê de `data`, e `@.a` lê um atributo do envelope, como `@.time`. O padrão é `^[$@](\.[A-Za-z0-9_-]+)+$`. Não há índice de lista, filtro nem expressão. Chave ausente e valor nulo são coisas diferentes, e cada ESPEC diz o que faz com cada uma.

### 7.4 Tratamento de erro

Em API HTTP:

- Erro responde com `application/problem+json` (RFC 9457): `type`, `title`, `status`, `detail`.
- `type` é `urn:bloco:<nome>:erro:<codigo>`, com o código em minúsculas e hífen. Em ferramenta, `urn:ferramenta:<nome>:erro:<codigo>`. No produto do desafio, `urn:produto:erro:<codigo>`.
- 400 para corpo malformado, 404 para recurso inexistente, 409 para conflito de estado, 413 para corpo maior que o limite, 422 para corpo bem formado e inválido, 500 para falha interna, 503 para dependência indisponível.
- A mensagem de erro não repete o conteúdo recebido.

Em processamento de evento:

- Erro que não se resolve tentando de novo, como evento malformado ou campo obrigatório ausente, leva à rejeição definitiva: a mensagem vai direto para as mensagens mortas, com o motivo.
- Erro que pode passar, como dependência fora do ar, é falha temporária: leva à rejeição com atraso e à pausa, descritas abaixo.
- Nenhuma mensagem é descartada em silêncio. Toda mensagem lida termina confirmada, rejeitada ou devolvida pelo fim do prazo de visibilidade.
- Só se confirma a mensagem depois que todo o efeito dela foi publicado.
- Publicação que o transporte responde com `assinaturas` igual a zero não conta como efeito publicado, salvo configuração em contrário (`docs/CONTRATO-DO-TRANSPORTE.md`, seção 3).

Pausa. Vale igual para `ingestao`, `distribuidor` e `comunicacao`. Cada leitura conta como uma entrega no transporte; se a dependência está fora e o bloco continua lendo, mensagens boas gastam as entregas e vão para as mortas. A pausa existe para que uma parada custe no máximo uma entrega às mensagens que estavam em mãos, e nenhuma às outras. Isso vale enquanto o processo do bloco não reinicia; o limite está no fim desta parte.

1. Na falha temporária, o bloco rejeita a mensagem com `atraso_segundos` igual ao intervalo de pausa atual. As mensagens do mesmo lote que ainda não foram tratadas são rejeitadas com o mesmo atraso, sem processamento.
2. O intervalo começa em `pausa.inicial_segundos`, dobra a cada falha temporária seguida e para em `pausa.maxima_segundos`. Volta ao inicial quando uma mensagem é tratada e confirmada.
3. Durante o intervalo, o bloco não lê nenhuma mensagem. A pausa é do processo inteiro, e não de uma entrada.
4. No fim do intervalo, o bloco sonda a dependência que falhou, sem usar mensagem. Se a sonda falha, o intervalo dobra e a espera recomeça. Se passa, o bloco volta a ler, com `max` igual a 1 no tópico em que a falha ocorreu, até confirmar uma mensagem desse tópico, e só então retoma `leitura.max`. Os outros tópicos seguem com `leitura.max`. Assim, uma mensagem que sempre falha não gasta as entregas das outras, enquanto o processo não reinicia.

| Dependência que falhou | Sonda |
| :---- | :---- |
| o produto, na `ingestao` | `GET` em `destino.saude_url`; passa com status 200 |
| a `idempotencia`, na `ingestao` | `GET <idempotencia.url>/saude`; passa com status 200 |
| o transporte, por conexão recusada, fim de prazo ou status 5xx | a própria leitura: uma leitura que falha não consome entrega, com a ressalva de `docs/CONTRATO-DO-TRANSPORTE.md`, seção 2.3 |
| publicação sem assinante | não há o que sondar; o bloco volta a ler no fim do intervalo, e a mensagem serve de sonda |

Limites da pausa, que cada README repete: a mensagem que estava em tratamento e as do mesmo lote perdem uma entrega na parada; daí até a próxima confirmação, só a mensagem lida arrisca a entrega, salvo reinício do bloco; uma mensagem que sempre provoca falha temporária, com a dependência saudável, é reentregue até o limite de entregas e segura as outras durante cada intervalo; na publicação sem assinante, a mensagem usada como sonda chega ao limite de entregas se o assinante não aparecer.

A leitura unitária protege as outras mensagens contra uma mensagem ruim, com `max_entregas` de 2 ou mais. Várias ruins intercaladas com boas no mesmo tópico ainda podem levar boas para as mortas sem que elas sejam tratadas, porque cada confirmação devolve a leitura a `leitura.max`. Vale para os três blocos. `leitura.max` igual a 1 evita a perda em lote, ao preço de mais leituras.

O reinício do bloco desfaz essa proteção, mesmo com uma só ruim, porque a marca da leitura unitária vive só em memória:

- depois do reinício, a leitura volta a `leitura.max`, e as boas que vêm depois da ruim no lote perdem mais uma entrega. As que vêm antes dela são tratadas;
- as boas vão para as mortas quando todas as `max_entregas` leituras delas são em lote com a ruim. Isso pede um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: um com 2, quatro seguidos com 5, o padrão. Se uma dessas pausas passa sem reinício, nenhuma boa se perde;
- queda durante o tratamento da ruim, antes da rejeição, também gasta uma entrega do lote e entra na conta. Dois reinícios na mesma pausa contam como um;
- com uma ruim no lote e a dependência de pé, a perda chega a no máximo `leitura.max` menos 1 boas.

Com a dependência fora do ar, a perda não precisa de mensagem ruim e leva o lote inteiro. Cada leitura depois de um reinício falha na primeira mensagem e gasta uma entrega de todas. Com os mesmos reinícios, um em cada uma das primeiras `max_entregas` menos 1 pausas, e a dependência ainda fora na leitura seguinte ao último, as até `leitura.max` mensagens do lote vão para as mortas sem terem sido tratadas. Vale também para o destino sem assinante, com `recusar`. Isso pesa mais na `ingestao`, que sobe e desce com o produto. Sem reinício e com `max_entregas` de 2 ou mais, nenhuma se perde na `ingestao` enquanto a sonda falha.

O código fica assim nesta versão: guardar a marca pediria estado em disco em blocos que hoje não têm nenhum. Com a dependência de pé, `leitura.max` igual a 1 evita a perda das boas, e 2 só a reduz. Com a dependência fora, 1 também só a reduz: cada reinício gasta a entrega de uma mensagem, e não a do lote, mas a primeira da fila ainda pode chegar ao limite. `max_entregas` maior exige mais reinícios. A boa que foi para as mortas espera o reenvio. Os três blocos deram o mesmo resultado sobre o `transporte-local`, com uma ruim no lote e com a dependência fora: o produto na `ingestao`, e o assinante da saída nos outros dois; sobre a `ponte-de-transporte` e com várias ruins no lote, o reinício não foi testado.

Contadores comuns aos três, em `/saude`. Todos contam o que este processo fez; o desvio que o transporte faz sozinho, pelo limite de entregas, o bloco não vê, e quem o mostra é o `/saude` do transporte.

| Contador | O que conta |
| :---- | :---- |
| `lidos` | mensagens devolvidas pelas leituras |
| `confirmados` | mensagens confirmadas |
| `publicados` | eventos publicados com sucesso |
| `rejeitados` | rejeições com atraso feitas por este processo |
| `definitivos` | rejeições definitivas feitas por este processo |
| `sem_assinante` | publicações respondidas com `assinaturas` igual a zero |

Em todos os casos:

- O log vai para o stderr, uma linha JSON por fato, com `quando`, `nivel`, `bloco`, `mensagem` e, se houver, `evento_id` e `correlacao`. `nivel` aceita `info`, `aviso` e `erro`.
- A linha de log é escrita com caracteres ASCII, que é o padrão de `json.dumps`, termina em `\n` e é descarregada na hora. Assim ela não depende da codificação do terminal.
- O log nunca traz o conteúdo de `data`, que pode conter dado pessoal.

### 7.5 Saúde

Todo processo, inclusive o que só reage a eventos, responde `GET /saude` na própria porta.

```json
{
  "bloco": "distribuidor",
  "versao": "1.0.0",
  "estado": "ok",
  "pronto": true,
  "dependencias": { "transporte": "ok" },
  "contadores": { "lidos": 42, "confirmados": 42, "publicados": 84, "rejeitados": 0, "definitivos": 0, "sem_assinante": 0 }
}
```

- `estado` aceita `ok`, `degradado` e `indisponivel`. Os dois primeiros respondem 200, e o último, 503.
- `degradado` quer dizer que o bloco continua de pé, mas uma dependência falhou, ele está em pausa ou ainda não ficou pronto.
- `pronto` diz se o processo terminou de iniciar. Começa falso e, depois de verdadeiro, não volta a falso. `estado` só é `ok` com `pronto` verdadeiro.
- `dependencias`, em quem depende de outro processo, diz se cada um responde: `ok` ou `indisponivel`. A dependência pode estar `ok` com o bloco `degradado`, como na saída sem assinante.
- Os contadores vivem em memória e zeram a cada reinício.

Quando cada processo fica pronto:

| Processo | `pronto` passa a verdadeiro quando |
| :---- | :---- |
| `transporte-local`, `idempotencia` | o armazenamento foi aberto |
| `ponte-de-transporte` | o provedor respondeu a uma consulta de `/saude` pela primeira vez |
| `catalogo` | os descritores foram lidos, mesmo que nenhum seja válido |
| `ingestao`, `distribuidor`, `comunicacao` | a assinatura de cada tópico que o bloco lê foi criada no transporte |
| produto do desafio | está escutando |

Com o transporte fora do ar ao iniciar, o bloco que lê eventos não encerra: responde `degradado` com `pronto` falso e tenta criar as assinaturas de novo, com o intervalo da pausa. Quem sobe vários processos espera `pronto` verdadeiro de quem lê um tópico antes de iniciar quem publica nele (`docs/CONTRATO-DO-TRANSPORTE.md`, seção 3).

### 7.6 Configuração

- Configuração estrutural, como entradas, destinos e regras, fica em arquivo JSON. O caminho vem de `--config` ou da variável `<BLOCO>_CONFIG`.
- Configuração operacional vem de variável de ambiente: `<BLOCO>_PORTA`, `<BLOCO>_HOST`, `<BLOCO>_DADOS` e `TRANSPORTE_URL`.
- Precedência: variável de ambiente, depois arquivo, depois padrão.
- O endereço do transporte vem de `TRANSPORTE_URL`; se ela não existe, de `transporte.url` no arquivo; se nenhum dos dois existe, é `http://127.0.0.1:8090`. O objeto `transporte` é opcional no arquivo.
- O host padrão é `127.0.0.1`. Escutar em outra interface é escolha explícita.
- O diretório de dados padrão é `dados-locais`, na pasta de onde o processo foi iniciado. Ele está no `.gitignore`.
- Configuração inválida encerra o processo com código 2, antes de abrir porta ou ler mensagem, e a mensagem diz qual campo está errado. Campo desconhecido é configuração inválida.
- Caminho relativo dentro do arquivo de configuração é resolvido a partir da pasta do próprio arquivo.
- Todo arquivo de texto é lido com `encoding="utf-8-sig"` e escrito com `encoding="utf-8"` (decisão 10).

### 7.7 Portas

| Processo | Porta padrão | Variável |
| :---- | :---- | :---- |
| `transporte-local` | 8090 | `TRANSPORTE_PORTA` |
| `ponte-de-transporte` | 8090, a mesma do `transporte-local`, que ela substitui | `PONTE_PORTA` |
| `catalogo` | 8100 | `CATALOGO_PORTA` |
| `ingestao` | 8110 | `INGESTAO_PORTA` |
| `idempotencia` | 8120 | `IDEMPOTENCIA_PORTA` |
| `distribuidor` | 8130 | `DISTRIBUIDOR_PORTA` |
| `comunicacao` | 8140 | `COMUNICACAO_PORTA` |
| produto do desafio | 8200 | `PRODUTO_PORTA` |

Porta 0 pede ao sistema uma porta livre, e os testes usam esse recurso.

Linha de anúncio. Todo processo que abre porta escreve no stderr, uma única vez, depois de abrir a porta e antes de atender o primeiro pedido, esta linha de log, com a porta de fato em uso:

```json
{"quando": "2030-01-15T12:00:00Z", "nivel": "info", "bloco": "distribuidor", "mensagem": "escutando", "host": "127.0.0.1", "porta": 51234}
```

- `mensagem` é exatamente `escutando`. `porta` é inteiro. `bloco` é o nome do processo: o do bloco, `transporte-local`, `ponte-de-transporte` ou `produto`.
- A linha sai com qualquer porta, e não só com porta 0.
- Quem inicia o processo lê o stderr linha a linha, ignora o que não for JSON e para na primeira linha com `mensagem` igual a `escutando`. Depois disso, continua lendo o stderr em uma linha de execução à parte, até o processo terminar; sem isso, o processo trava quando o cano enche.
- O modo MCP do `catalogo` não abre porta e não escreve essa linha.

Servidor HTTP. Vale para todo processo:

- O servidor atende em várias linhas de execução (`ThreadingHTTPServer`), com `request_queue_size` de 64. O padrão da biblioteca, 5, recusa conexões simultâneas no Windows.
- `allow_reuse_address` fica falso no Windows (`os.name == "nt"`) e verdadeiro nos demais sistemas. No Windows, o reuso de endereço deixa dois processos escutarem a mesma porta sem erro, o que esconde instância duplicada.
- Se a porta não pode ser aberta, o processo escreve uma linha de log de `nivel` `erro` e encerra com código 3.
- O processo é encerrado por quem o iniciou, sem aviso; no Windows não há sinal de término. Nenhum processo depende de rotina de saída: o que precisa durar é gravado a cada operação.

### 7.8 Como rodar e testar

Cada bloco roda a partir da própria pasta. Os comandos são iguais em PowerShell e em bash.

```
cd blocos/idempotencia
python -m idempotencia
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Na raiz, `python testar.py` roda os testes de todas as pastas (seção 7.11). `python -m verificador`, a partir de `ferramentas/verificador`, confere as convenções.

Regras para os testes:

- Em `blocos/` e `ferramentas/`, cada pasta testa a si mesma, sem subir outro bloco e sem importar código de fora. A exceção é o teste de equivalência da `ponte-de-transporte`, que sobe também o `transporte-local`, em processo separado, para comparar as respostas.
- Teste que precisa do transporte ou de outro bloco usa um substituto escrito dentro da própria pasta `testes/`, que responde conforme o contrato.
- Imports permitidos. No pacote do bloco: a biblioteca padrão e o próprio pacote. Nos arquivos de `testes/`: a biblioteca padrão, o pacote do bloco e o pacote `testes` da mesma pasta. O pacote do bloco nunca importa `testes`. É o que a regra `R06` do `verificador` cobra. A `ponte-de-transporte` importa também o `boto3`, conforme o `EXCECAO.md` dela.
- Teste usa porta 0 e diretório temporário. Nenhum teste depende de porta fixa nem deixa arquivo no repositório. Para descobrir a porta, o teste lê a linha de anúncio (seção 7.7).
- Os testes rodam com `python` e com `py -3.11`. O README registra as duas versões e o resultado de cada uma. Sem a rodada na 3.11, o README não afirma a versão mínima.
- A prova de ponta a ponta fica em `desafio/aceite/`. Os testes de `executar/` também sobem todos os processos, com um desafio mínimo próprio.
- O critério que depende de outras pastas do repositório não vira teste da pasta: é conferência de integração, feita por quem implementa `desafio/` e registrada no README da raiz.

### 7.9 Versão e mudança de contrato

- A versão do bloco está só no `bloco.json`. O processo a lê de lá para responder em `/saude`.
- Ferramenta não tem `bloco.json`. A versão dela é a constante `VERSAO`, no `__init__.py` do pacote, e é o que o `/saude` do `transporte-local` responde.
- Acrescentar campo opcional é mudança compatível. Remover campo, mudar tipo ou mudar o sentido de um campo quebra o contrato e sobe o primeiro número da versão.
- Formato de `data` que muda de forma incompatível ganha novo `type`, com `v2`, e o antigo continua sendo emitido pelo prazo combinado com os consumidores.
- Toda mudança entra no `CHANGELOG.md` do bloco.

### 7.10 Critérios comuns

Valem para todo bloco e para o `transporte-local`, além dos critérios da ESPEC de cada um. O `verificador`, que não abre porta, cumpre só o C5 e o C6. Cada um vira teste na pasta, com o código no nome do teste.

| Código | Critério |
| :---- | :---- |
| `C1` | Com porta 0, o processo escreve no stderr a linha de anúncio da seção 7.7, e `GET /saude` responde na porta anunciada. |
| `C2` | `/saude` traz `bloco`, `versao`, `estado` e `pronto`, e `pronto` segue a tabela da seção 7.5. |
| `C3` | Com a porta já ocupada por outra instância, o processo encerra com código 3. No Windows, isso vale mesmo com o reuso de endereço que a biblioteca liga por padrão. |
| `C4` | Toda linha escrita no stderr é JSON de uma linha, com `quando`, `nivel`, `bloco` e `mensagem`. |
| `C5` | Texto acentuado lido de arquivo e devolvido pelo processo sai igual, com `python` e com `py -3.11`. Arquivo de configuração ou descritor gravado com marca de ordem de bytes é aceito. |
| `C6` | Os testes passam com `python` e com `py -3.11`, e o README registra as duas rodadas. |

### 7.11 Arquivos da raiz

`README.md`, `testar.py`, `test_testar.py` e `.gitignore` não pertencem a nenhum bloco. O dono deles é quem implementa `desafio/`, que é a última pasta a ficar pronta e a única que conhece o conjunto.

`testar.py` é script de apoio, com teste em `test_testar.py`, que roda com `python -m unittest test_testar`:

- `python testar.py` roda as pastas de `blocos/`, as de `ferramentas/` e `executar/` ao mesmo tempo, com no máximo 4 processos, e escreve os resultados nessa ordem, alfabética em cada grupo. `desafio/` roda depois, sozinha, porque sobe todos os processos.
- Em cada uma, roda `-m unittest discover -s testes -t .` com o mesmo interpretador que o executa (`sys.executable`), em processo separado e com a pasta como diretório de trabalho. Assim, `py -3.11 testar.py` roda tudo na 3.11.
- Escreve uma linha por pasta, com o nome e `ok` ou `falhou`. Se algum teste foi pulado, o número aparece ao lado do `ok`. Pasta sem `testes/`, ou em que nenhum teste foi encontrado, conta como falha. O detalhe da falha vai para o stderr.
- Devolve 0 se todas passaram e 1 se alguma falhou. Não importa código de nenhuma pasta.

O `README.md` da raiz diz o que é o repositório, lista os blocos e as ferramentas com uma frase cada, mostra como rodar os testes e o desafio e registra o que foi rodado: as duas versões de Python, o `verificador` na raiz e a prova de aceite do desafio.

## 8. O que este projeto não prova

- Os blocos, as ferramentas e o desafio têm testes, e o README de cada pasta registra as rodadas. Elas foram feitas no Windows. Em Linux, as rodadas foram em contêiner com Python 3.11, sem `boto3` nem emulador; o README da raiz diz o que passou nelas.
- O contrato do transporte foi desenhado para caber em sistemas de fila com confirmação, prazo de visibilidade e mensagens mortas. A `ponte-de-transporte` testa essa afirmação contra um emulador de tópico e filas. Contra o provedor real e contra outros brokers, ela continua sendo de projeto.
- O servidor MCP segue a revisão 2026-07-28, lida em modelcontextprotocol.io em 29 de dezembro de 2026, e aceita também a abertura por `initialize` da revisão 2025-11-25. A compatibilidade com cada aplicação cliente só fica provada quando alguém a conectar.
- Os módulos Terraform são aplicados só no emulador local. O emulador não cobra permissão, e nenhum módulo vai a conta real.
- Nenhum bloco foi medido sob carga, e a autenticação entre processos ficou de fora (seção 4).

## 9. Objeções consideradas

Uma leitura hostil do projeto apontou seis bloqueadores e dezoito pontos menores. Os bloqueadores e a maior parte dos menores viraram mudança neste documento, nas ESPEC e nos contratos. Esta seção registra os pontos em que a decisão foi manter o desenho, no todo ou em parte, e por quê.

| Objeção | Decisão | Motivo |
| :---- | :---- | :---- |
| Terraform sem código que o use: o módulo provisiona fila e tabela para um adaptador e um armazenamento que não existem. | Mantido, com aviso sem rodeio no README e `apply` no emulador. | O autor pediu blocos com infraestrutura. O adaptador ficou de fora pela decisão de só usar a biblioteca padrão (seção 4). O módulo vale como declaração do que o bloco precisa e como registro da exceção de portabilidade do ADR-01. O texto não o vende como mais do que isso. |
| O `catalogo` tem escopo no limite: HTTP, busca e duas eras de MCP, acima da meta de 400 linhas da ESPEC. | Mantidas as duas portas de entrada e as duas eras. | Sem a porta MCP, o bloco não sustenta a tese do repositório. Sem a abertura por `initialize`, ele não fala com aplicação cliente anterior à revisão 2026-07-28, e não se sabe qual o leitor usa. A meta de linhas é alarme, e não muro. O pacote tem 467 linhas não vazias, e a decisão entre rever a meta e tirar o filtro por `forma` está em aberto. |
| O `catalogo` lê a árvore de pastas dos outros blocos, sem registro, o que limita a implantação independente. | Mantido. | Um registro com publicação por API pede armazenamento, autenticação e regra de quem pode publicar: é outro bloco. Aqui o descritor mora com o bloco e muda por revisão de código. `CATALOGO_RAIZES` aceita qualquer pasta, de modo que o catálogo roda longe do repositório desde que receba uma cópia dos descritores e dos contratos. O limite está dito na ESPEC. |
| O descritor é validado à mão em dois lugares, no `catalogo` e na regra `R02` do `verificador`, que podem divergir. | Mantidos os dois, com fonte única. | Os dois leem, em tempo de execução, a lista de obrigatórios e os valores aceitos do mesmo arquivo, `blocos/catalogo/contrato/bloco.schema.json`. É consumo de contrato, e não de código. O que cada um confere além disso está na própria ESPEC. |
| A `ingestao` dificilmente cabe em 400 linhas. | Escopo reduzido, e não dividido. | Saíram a linha de execução por entrada, a memória de primeira leitura e a pausa com mensagem de sonda. Ficaram os dois modos de idempotência, porque a escolha entre eles é uma das perguntas do desafio. Ainda assim o pacote passou da meta, com 811 linhas não vazias, e o modo `seguir` continua nele. A decisão entre rever a meta e reduzir o escopo está em aberto. |
| A pausa usa mensagens como sonda. | Trocada por sonda sem mensagem, com um resto assumido. | A sonda agora é a rota de saúde da dependência. Sobrou um caso sem sonda possível, a publicação sem assinante, descrito na seção 7.4. |
| A busca do `catalogo` não trata plural nem gênero. | Mantida a comparação por parte de palavra, sem radical. | Reduzir palavra ao radical em português pede regra que não cabe no escopo. O vocabulário mínimo da seção 7.2 traz as variações que o cenário usa. O preço é manter essa lista à mão. |
| O motivo da rejeição com atraso não é guardado pelo transporte. | Mantido. | O motivo de cada falha temporária está no log do bloco que rejeitou. Guardar o histórico por mensagem aumentaria o armazenamento da ferramenta sem mudar o que o desafio mostra. |
| Não conferido: o código `-32602` para pedido MCP sem `_meta` em stdio. | Mantido como decisão de projeto. | A ESPEC do `catalogo` marca o ponto como não conferido na especificação. |
