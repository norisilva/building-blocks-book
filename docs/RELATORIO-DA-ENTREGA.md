# Relatório da entrega

Este documento é a fonte dos capítulos do livro que descrevem este repositório. Cada fato traz o comando que o prova ou diz de onde veio. Há três origens:

- **conferido:** rodado de novo em 30 de dezembro de 2026, durante a escrita deste relatório;
- **relato do QA:** rodado pela verificação de caixa-preta do mesmo dia, e não repetido aqui;
- **registro:** escrito no README, na ESPEC ou no CHANGELOG, e não repetido aqui.

Sem indicação, vale "conferido". Os comandos partem da raiz do repositório, salvo aviso. Ambiente: Windows, Python 3.15.3 e 3.11.9; Linux em contêiner `python:3.11-slim`, Python 3.11.18, sobre WSL2.

**De que hora são os números.** As linhas, os testes e as versões da seção 2 foram contados de novo entre 1h18 e 1h22 de 30 de dezembro de 2026, no Windows. A primeira versão deste relatório é de 1h04. Depois dela, `comunicacao`, `distribuidor` e `verificador` mudaram de versão. O que segue valendo só para a versão anterior está indicado no lugar.

## 1. O que foi construído

Um cenário hipotético em que pedidos chegam por três tópicos, em três formatos, e um produto decide se aceita cada um. Cinco blocos cuidam do resto. O leitor escreve só a função `decidir`.

| Peça | Papel | Forma de operar |
| :---- | :---- | :---- |
| `catalogo` | descreve os blocos para pessoas, por HTTP, e para agentes de IA, por MCP | serviço de rede |
| `ingestao` | lê os tópicos, converte, chama o produto e publica a resposta | componente acoplado em tempo de execução, um por produto |
| `idempotencia` | diz se uma chave já foi processada | serviço de rede |
| `distribuidor` | publica uma projeção de cada evento em vários tópicos | orientado a eventos |
| `comunicacao` | escolhe o modelo de texto e publica o pedido de envio por canal | orientado a eventos |
| `transporte-local` | tópicos sobre HTTP com SQLite | ferramenta, não é bloco |
| `ponte-de-transporte` | o mesmo contrato sobre SNS e SQS de um emulador | ferramenta, não é bloco |
| `verificador` | confere as convenções, inclusive a de não importar código de outro bloco | ferramenta, não é bloco |

Há ainda `executar/`, que sobe e encerra tudo, e `desafio/`, com o esqueleto do produto, os exemplos, o aceite e uma solução de referência. Na solução, `decisao.py` tem 25 linhas, e o teste dela, 50 (`wc -l desafio/solucao-de-referencia/*.py`).

Nenhum bloco importa código de outro. A regra `R06` do `verificador` lê as instruções `import` e não achou violação: em `ferramentas/verificador`, `python -m verificador` e `py -3.11 -m verificador` não escreveram nada e saíram com código 0. A regra não enxerga import montado em tempo de execução.

## 2. Tamanho, testes e contratos

| Pasta | Produção: linhas | Produção: não vazias | Teste: linhas | Teste: não vazias | Testes |
| :---- | ----: | ----: | ----: | ----: | ----: |
| `blocos/catalogo` | 569 | 467 | 599 | 496 | 45 |
| `blocos/comunicacao` | 662 | 534 | 752 | 651 | 44 |
| `blocos/distribuidor` | 660 | 537 | 798 | 689 | 45 |
| `blocos/idempotencia` | 470 | 385 | 476 | 405 | 32 |
| `blocos/ingestao` | 1006 | 811 | 908 | 772 | 60 |
| **os cinco blocos** | **3367** | **2734** | **3533** | **3013** | **226** |
| `ferramentas/ponte-de-transporte` | 811 | 674 | 715 | 606 | 34 |
| `ferramentas/transporte-local` | 590 | 498 | 620 | 524 | 45 |
| `ferramentas/verificador` | 353 | 276 | 415 | 342 | 42 |
| `executar` | 416 | 349 | 279 | 226 | 19 |
| `desafio` | 771 | 624 | 755 | 619 | 48 |

São 414 testes nas dez pastas, mais 5 de `test_testar.py`.

Como foi contado:

- só arquivos `.py`, com comentário incluído. "Teste" é o que está em `testes/` ou começa com `test_`, inclusive os substitutos e os dados de apoio;
- em `desafio`, a produção inclui o aceite, o servidor do produto e a solução de referência, e as linhas de teste incluem o `test_decisao.py` da solução. Os 48 testes são só os de `desafio/testes`;
- fora da tabela: `blocos/ingestao/exemplos/produto_minimo.py`, com 34 linhas, `testar.py`, `test_testar.py` e o Terraform, com 180 linhas na `ingestao` e 93 na `idempotencia`, contando a pasta `exemplo/`;
- o número de testes sai deste comando, na pasta de cada peça:

```
python -c "import unittest;print(unittest.defaultTestLoader.discover('testes',top_level_dir='.').countTestCases())"
```

O comando da etapa 8 do desafio, que conta os blocos sem os testes, dá **3401**: são as 3367 linhas mais as 34 do produto mínimo. O README do desafio mostra o mesmo número.

A meta era de umas 400 linhas de produção por bloco. Em linhas não vazias, só a `idempotencia` ficou abaixo dela. A `ingestao` passou do dobro, e o README dela diz por quê. O limite serviu de alarme, e não de trava.

| Peça | Versão | Contratos, em `contrato/` |
| :---- | :---- | :---- |
| `catalogo` | 1.0.0 | `openapi.json` (OpenAPI 3.1.0), `mcp.json`, `bloco.schema.json` |
| `comunicacao` | 1.0.2 | `asyncapi.json` (AsyncAPI 3.0.0), `configuracao.schema.json` |
| `distribuidor` | 1.0.1 | `asyncapi.json` (AsyncAPI 3.0.0), `configuracao.schema.json` |
| `idempotencia` | 1.0.1 | `openapi.json` (OpenAPI 3.1.0) |
| `ingestao` | 1.0.0 | `asyncapi.json` (AsyncAPI 3.0.0), `destino.openapi.json`, `configuracao.schema.json` |
| `transporte-local` | 1.0.0 | `openapi.json` (OpenAPI 3.1.0) |
| `ponte-de-transporte` | 0.1.2 | não tem pasta própria: cumpre `docs/CONTRATO-DO-TRANSPORTE.md` |
| `verificador` | 1.0.1 | `relatorio.schema.json` |

No `estado` do descritor, `catalogo`, `idempotencia` e `ingestao` se declaram `estavel`; `comunicacao` e `distribuidor`, `experimental`.

## 3. A saída real dos testes

`python testar.py`, Python 3.15.3 no Windows, com `boto3` e o emulador no ar. A rodada começou à 1h18, já com as versões da seção 2:

```
blocos/catalogo ok
blocos/comunicacao ok
blocos/distribuidor ok
blocos/idempotencia ok
blocos/ingestao ok
ferramentas/ponte-de-transporte ok
ferramentas/transporte-local ok
ferramentas/verificador ok
executar ok
desafio ok
```

O código de saída dessa rodada não foi guardado. A anterior, de antes das três mudanças de versão, saiu com código 0 em cerca de 3 min 30 s.

`py -3.11 testar.py`, Python 3.11.9 no Windows, sem `boto3`, à 1h20, em menos de 1 min 20 s:

```
blocos/catalogo ok
blocos/comunicacao ok
blocos/distribuidor ok
blocos/idempotencia ok
blocos/ingestao ok
ferramentas/ponte-de-transporte ok (pulados: 30)
ferramentas/transporte-local ok
ferramentas/verificador ok
executar ok
desafio ok
```

Código de saída 0.

`python testar.py` em Linux, com uma cópia do código dentro do contêiner, sem `boto3` nem emulador. A rodada é de antes da 1h04, com `comunicacao` 1.0.1, `distribuidor` 1.0.0 e `verificador` 1.0.0. A rodada foi repetida depois da 1h18, com as versões atuais (1.0.2, 1.0.1 e 1.0.1): dez pastas `ok`, com os mesmos 30 testes pulados, verificador sem violação e aceite com falhas aprovado, todos com código 0. A saída abaixo é da primeira:

```
blocos/catalogo ok
blocos/comunicacao ok
blocos/distribuidor ok
blocos/idempotencia ok
blocos/ingestao ok
ferramentas/ponte-de-transporte ok (pulados: 30)
ferramentas/transporte-local ok
ferramentas/verificador ok
executar ok
desafio ok
```

Código de saída 0.

**Essa foi a segunda rodada em Linux.** Na primeira, `executar` falhou: o teste que interrompe o `subir.py` esperou 90 segundos e desistiu. O roteiro da rodada havia posto o comando em segundo plano com `&`, e um shell sem controle de tarefas faz o processo nascer ignorando a interrupção. A causa foi isolada com o mesmo teste, em `executar/`, em dois contêineres:

| Comando | Resultado |
| :---- | :---- |
| `trap "" INT; python -m unittest testes.test_scripts -k interrupcao` | `FAILED (errors=1)`, em 90,7 s |
| `python -m unittest testes.test_scripts -k interrupcao` | `OK`, em 0,7 s |

O código não foi mudado. Quem iniciar o `subir.py` em segundo plano em um script desses precisa encerrá-lo de outro jeito.

`python -m unittest test_testar`: `Ran 5 tests`, `OK`, no Windows com as duas versões e no Linux.

## 4. O aceite do desafio

Contra o esqueleto, sem a função escrita, no Windows e no Linux:

```
$ python desafio/aceite
aceite falhou: falta escrever a função decidir, no arquivo desafio/esqueleto/produto/decisao.py
```

Código 1, como deve ser: o aceite não passa sem o trabalho do leitor.

Contra a solução, no Windows:

```
$ python desafio/aceite --decisao desafio/solucao-de-referencia/decisao.py
ok: critérios 7 a 14, fluxo completo
aceite passou
```

Contra a solução e com falhas provocadas, no Windows com 3.15.3 e no Linux com 3.11.18. A rodada do Windows foi repetida à 1h22, com as versões atuais, e saiu com código 0:

```
$ python desafio/aceite --decisao desafio/solucao-de-referencia/decisao.py --com-falhas
ok: critérios 7 a 14, fluxo completo
ok: critério 15, evento repetido
ok: critério 16, idempotencia parada e religada
ok: critério 17, produto parado e religado
ok: critério 18, distribuidor parado e religado
ok: critério 19, decidir com exceção
ok: critério 20, ingestao antes do distribuidor
aceite passou
```

Sobre a ponte, com a `ponte-de-transporte` de pé em porta livre e prefixo próprio no emulador, Python 3.15.3 no Windows:

```
$ python desafio/aceite --decisao desafio/solucao-de-referencia/decisao.py --transporte-url http://127.0.0.1:<porta>
ok: critérios 7 a 14, fluxo completo
aceite passou
```

A troca do transporte não mudou nenhum bloco. Os cenários de `--com-falhas` não rodam sobre a ponte: cada um sobe o próprio transporte. O aceite também não apaga o que cria no emulador. Esta rodada deixou 18 filas, 7 tópicos e 9 assinaturas, removidos à mão pelo prefixo.

No fluxo dos exemplos, entram 17 eventos e saem 15 decisões, 7 lançamentos contábeis, 15 saídas analíticas e 21 pedidos de envio, com uma mensagem morta em `pedidos.canal-b` (relato do QA, no Windows e no Linux, com `executar/subir.py` e `executar/publicar_exemplos.py`).

## 5. O que o Terraform provou e o que não provou

Rodado em uma cópia do repositório, com Terraform 1.17.3, provedor `hashicorp/aws` 6.75.0 e LocalStack 2026.12.2. Todos os comandos saíram com código 0.

| Comando | `ingestao` | `idempotencia` |
| :---- | :---- | :---- |
| `terraform init -backend=false` e `terraform validate`, em `terraform/` | `Success! The configuration is valid.` | `Success! The configuration is valid.` |
| `terraform fmt -check -recursive`, em `terraform/` | sem diferença | sem diferença |
| `tflocal init` e `tflocal validate`, em `terraform/exemplo/` | `Success! The configuration is valid.` | `Success! The configuration is valid.` |
| `tflocal apply -auto-approve -input=false` | `Apply complete! Resources: 11 added, 0 changed, 0 destroyed.` | `Apply complete! Resources: 2 added, 0 changed, 0 destroyed.` |
| `tflocal destroy -auto-approve -input=false` | `Destroy complete! Resources: 11 destroyed.` | `Destroy complete! Resources: 2 destroyed.` |

**Provou** que o módulo é válido e que os recursos são criados e removidos no emulador. A ligação entre o tópico e a fila faz parte dos 11 recursos. A mensagem publicada no tópico que chega à fila de assinatura é registro, no README da `ingestao`, e não foi repetida.

**Não provou:**

- permissão: o emulador não cobra política de acesso. Uma prova anterior, em `docs/AMBIENTE-DE-CONSTRUCAO.md`, viu a mensagem chegar à fila sem política nenhuma (registro);
- custo e comportamento de produção. Nada foi aplicado em conta real;
- o desvio para a fila de mensagens mortas do módulo e a expiração nativa da tabela em ação;
- que os blocos funcionam sobre esses recursos. **Nenhuma linha dos blocos usa o que os módulos criam:** faltam os adaptadores. A ponte também cria os próprios recursos e não usa os do módulo.

## 6. As falhas que ensinam

As falhas vieram das revisões e do QA. Nas três primeiras, a correção foi desfeita em uma cópia, e o teste que a protege foi rodado: ele falhou nas três. Isso foi feito antes da 1h04 e não foi repetido nas versões atuais. O que se prova aqui é que o teste pega o defeito.

### 6.1 Uma mensagem ruim levava as boas para as mortas

- **O defeito:** o bloco lê um lote. A primeira mensagem falha, e ele devolve o lote inteiro. Cada devolução gasta uma entrega de todas. Quando o limite acaba, as boas vão para as mortas sem terem sido tentadas.
- **O que mudou:** depois de uma falha temporária, `ingestao`, `distribuidor` e `comunicacao` leem uma mensagem por vez até confirmar alguma. O preço é vazão menor nesse período.
- **A prova:** sem a correção, no `distribuidor` e na `ingestao`, `python -m unittest testes.test_falhas -k ruim_nao_leva` e `python -m unittest testes.test_ciclo -k ruim_nao_leva` mostram as mortas `['ruim', 'boa1', 'boa2']` no lugar de `['ruim']`.
- **O que continua:** várias ruins intercaladas com boas ainda podem levar boas para as mortas. Os README dizem isso, e no `distribuidor` há um teste que registra o limite. Reinícios do bloco também podem, mesmo com uma só ruim, porque a marca da leitura unitária vive só em memória: basta um, na primeira pausa, com `max_entregas` 2, e são quatro seguidos, um por pausa, com 5, o padrão. Isso foi reproduzido nos três blocos, sobre o `transporte-local`, e não tem teste na suíte. O código ficou como está, porque guardar a marca pediria estado em disco no bloco. Com a dependência fora do ar, os mesmos reinícios levam o lote inteiro para as mortas, sem nenhuma ruim; também foi reproduzido nos três. `leitura.max` igual a 1 evita a perda no caso da ruim e só a reduz com a dependência fora (`docs/ARQUITETURA.md`, seção 7.4).
- **A lição:** contar entregas por mensagem não isola a falha quando a devolução é por lote.

### 6.2 O JSON que escapava acento e estourava o limite

- **O defeito:** por padrão, `json.dumps` troca cada letra acentuada por seis caracteres, como em `\u00e9`. Em UTF-8, ela ocupa dois bytes. Um evento aceito na entrada podia ser recusado com `413` na saída.
- **O que mudou:** os blocos publicam em UTF-8, sem escape.
- **A prova:** um texto de 125 mil letras "é" vira 750.002 bytes com escape e 250.002 sem ele, para um limite de 262.144. Sem a correção, `python -m unittest testes.test_falhas -k acentuado`, no `distribuidor`, falha com `destino contabil: transporte respondeu 413`.
- **A lição:** o limite é de bytes no fio, e não de caracteres. Quem testa só com texto sem acento não vê a diferença.

### 6.3 O prazo valia por operação, e não no total

- **O defeito:** o `timeout` do soquete recomeça a cada leitura. Um produto que responde em gotas, um byte de cada vez, segura o bloco por muito mais tempo que o configurado.
- **O que mudou:** a `ingestao` conta o prazo desde o início da conexão e corta a leitura da resposta nele.
- **A prova:** com prazo de 0,3 s e sem a correção, `python -m unittest testes.test_http_json -k gotas` falha nos três casos; em um deles, a chamada levou 7,5 s.
- **O que continua:** conexão e envio ainda têm o prazo inteiro por operação. O README da `ingestao` diz isso.
- **A lição:** um prazo no código não quer dizer que a chamada termina nele. A pergunta é de que relógio ele depende.

### 6.4 O registro vazio que o verificador aprovava

- **O defeito:** um registro vazio passava pela conferência (relato das revisões; a versão antiga do código não foi rodada de novo).
- **O que mudou:** a `R07` cobra provedor, motivo e custo de saída preenchidos no `bloco.json`, e a `R08`, os campos de `como_falha`. Em uma cópia com o motivo em branco e `modos` igual a `[""]`, a saída foi esta, com código 1:

```
ingestao: R07: portabilidade.excecao sem motivo
ingestao: R08: como_falha sem modos
```

- **A segunda correção:** até a 1.0.0, do arquivo `terraform/EXCECAO.md` a `R07` só conferia a existência, e o arquivo vazio passava com código 0. A 1.0.1 recusa o arquivo vazio, só com espaço em branco ou ilegível em UTF-8, e o teste `test_11_terraform_sem_excecao_gera_r07` cobra isso. Em uma cópia com o arquivo da `ingestao` vazio, a saída foi `ingestao: R07: terraform/EXCECAO.md sem conteúdo`, com código 1.
- **O que continua:** a regra não julga o texto. Uma palavra qualquer no arquivo basta para passar.
- **A lição:** verificação automática prova que o campo foi preenchido, e não que alguém pensou no que escreveu. O resto é revisão de gente.

### 6.5 O erro que só aparecia quando a suíte era cortada

- **O defeito aparente:** a suíte da `ponte-de-transporte` registrou `ERROR` em uma rodada e passou nas dez seguintes. Parecia um teste intermitente.
- **A causa, provada:** o prazo de quem rodava a suíte. O corte encerra o processo da ponte antes do `unittest`, e o teste em curso falha por falta dela. Cortada aos 100 s, a última linha foi `test_falha_ao_enterrar_a_esgotada_nao_perde_a_boa ... ERROR`, o mesmo teste do relato. Cortes aos 50 s e aos 65 s deram `ERROR` no teste que estava em curso.
- **A contraprova:** sem corte, 12 suítes completas ao mesmo tempo deram `OK`, com 34 testes cada, entre 188 s e 198 s. Outras dez rodadas também passaram.
- **O que mudou:** só a documentação. Os README da raiz e da ponte pedem um limite de 400 s ou mais e avisam que o corte deixa filas e tópicos `ponte-teste-*` no emulador.
- **A lição:** antes de chamar um teste de intermitente, vale perguntar quem encerrou o processo, e quando.

Os cortes e as rodadas simultâneas são da apuração de 30 de dezembro de 2026 e não foram repetidos aqui. À 1h22, depois de uma suíte completa, não havia fila nem tópico `ponte-teste-*` no emulador.

### 6.6 A dependência que seguia indisponível depois de voltar

- **O defeito:** depois de uma publicação recusada com 503, o `/saude` da `comunicacao` mantinha `dependencias.transporte` em `indisponivel` até a próxima confirmação. Com a fila vazia, a confirmação não vinha, e o campo acusava um transporte que já respondia. No `distribuidor`, a leitura vazia limpava o campo, mas a leitura com mensagem não.
- **O que mudou:** na `comunicacao` 1.0.2 e no `distribuidor` 1.0.1, a primeira leitura que dá certo devolve o campo a `ok`. A regra de `estado` não mudou: o bloco segue `degradado` até confirmar uma mensagem. Na `comunicacao`, a devolução recusada pelo transporte também marca `indisponivel`; a aceita não limpa o campo, porque esconderia a causa no início da pausa.
- **A prova:** os testes novos falharam antes da correção e passaram depois (relato de quem corrigiu). Aqui, as suítes já corrigidas passaram nas duas versões do Python.
- **O que continua:** na `ingestao` e no `distribuidor`, a devolução recusada durante uma pausa por outra causa não marca `indisponivel`; a leitura seguinte acerta o campo. Isso foi visto na leitura do código, e não em teste (relato de quem corrigiu).
- **A lição:** o estado do bloco e o da dependência são perguntas diferentes, e cada um precisa do próprio sinal de recuperação.

### 6.7 Outras do QA

| Achado | O que mudou |
| :---- | :---- |
| O README do `catalogo` dizia que `comunicacoes` não encontrava `comunicacao`, e encontrava, porque a variação está em `palavras_chave` | o exemplo foi trocado. Foi o único bloqueador do QA, e era da documentação |
| Na `comunicacao`, `/saude` usava `degradado` para o transporte, valor que os outros blocos não usam | versão 1.0.1, só com `ok` e `indisponivel` |
| O descritor da `idempotencia` calava o limite do desenho: o consumidor faz o efeito, cai antes de concluir, e a reentrega repete o efeito | o modo de falha entrou no `bloco.json`, que é o que um agente lê |
| `testar.py` escrevia `ok` com 30 testes pulados | agora mostra `ok (pulados: 30)` |
| Com a porta ocupada, o `subir.py` não dizia a causa | a mensagem diz que a porta está em uso e sugere `--portas-livres` |
| Na `idempotencia`, a espera pedida ao SQLite é de 1 s, mas o `503` por arquivo travado levou cerca de 1,8 s no Windows (registro) | mudou a documentação, e não o tempo. Fica perto do limite padrão de 2 s da `ingestao` |

## 7. O que ficou de fora

Os motivos estão em `docs/ARQUITETURA.md`, seção 4.

- Viraram configuração de um bloco: conversor de formato, publicador contábil e publicador analítico.
- Virou parte da `ingestao`: o enriquecedor técnico.
- Não existem: envio real de SMS, WhatsApp e e-mail, registro de esquemas, servidor de configuração, bloco de observabilidade, trilha de auditoria, autenticação entre blocos, adaptador de broker real e template de bloco novo.
- Biblioteca comum de transporte e log: recusada, porque acoplaria os blocos em tempo de compilação. O preço é código repetido.

## 8. O que não foi testado

- Carga, custo, produção e conta real de nuvem.
- A ponte contra o emulador a partir do Linux: 30 dos 34 testes foram pulados. Linux fora de contêiner e com Python diferente do 3.11 também não.
- O servidor MCP com uma aplicação cliente real, e o prompt do desafio com um agente de verdade.
- Disco cheio no `transporte-local`, e a validade de 14 dias das mensagens na ponte.
- O reinício de um bloco durante a pausa sobre a `ponte-de-transporte`, e com várias mensagens ruins no lote.
- Os blocos como leitores da ponte quando ela demora a levar esgotadas para as mortas. Com um cliente de teste e atraso posto no provedor, uma boa do mesmo lote foi para as mortas sem ter chegado a ninguém. É um limite aceito nesta versão, com as condições no README da ponte.
- A queda exata entre publicar e confirmar, na caixa-preta (relato do QA).
- Exemplos e respostas contra os esquemas com um validador completo de JSON Schema (relato do QA).

Uma dúvida segue aberta: em uma sessão do QA, a extensão C do desafio mostrou 27 envios, e não 26. Outras sete rodadas deram 26. A hipótese, não provada, é que outro processo publicou na mesma porta.

## 9. Higiene dos arquivos

Busca repetida à 1h21, por nome em toda a árvore e por conteúdo nos 240 arquivos que o `.gitignore` não cobre, com a pasta `.git` de fora:

| O que se procurou | Resultado | Coberto pelo `.gitignore`? |
| :---- | :---- | :---- |
| `__pycache__` | existe, gerado pelos testes | sim, com `*.pyc` |
| `.terraform/`, `*.tfstate*`, `localstack_providers_override.tf` | nenhum | sim |
| banco local (`*.sqlite*`, `*.db`), `dados-locais/` | nenhum | `dados-locais/` e `*.sqlite`, com os arquivos auxiliares, sim; `*.db` não |
| `.env`, `*.log` | nenhum | sim |
| segredo, chave ou senha | nenhum. O único valor atribuído a uma chave é o texto fictício `do-ambiente`, em um teste da ponte | não se aplica |
| nome de usuário e caminho da máquina | nenhum. `docs/AMBIENTE-DE-CONSTRUCAO.md` usa variáveis de ambiente | não se aplica |

A busca por segredo usou padrões de chave de nuvem, de chave privada, de token e de senha atribuída a texto. Ela não prova ausência de segredo em outro formato. Os endereços de e-mail achados são todos de `example.com`. Os dois `.terraform.lock.hcl`, nas pastas `terraform/exemplo/`, ficam de propósito fora do `.gitignore`: eles fixam a versão do provedor.

O `.gitignore` passou a cobrir `*.sqlite`, `*.sqlite-journal`, `*.sqlite-wal`, `*.sqlite-shm` e `*.log`. Com isso, os bancos `chaves.sqlite` e `transporte.sqlite` ficam cobertos mesmo quando `IDEMPOTENCIA_DADOS` ou `TRANSPORTE_DADOS` aponta para outra pasta dentro do repositório.
