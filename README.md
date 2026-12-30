# Building blocks do livro

Código que acompanha o livro "Acelerando a Inovação: A Estratégia de Building Blocks". São cinco building blocks pequenos, três ferramentas e um desafio: um produto em que falta só a regra de negócio, e quem a escreve é você.

O repositório serve para estudar as escolhas e o preço de cada uma. Ele não é uma arquitetura recomendada. O cenário é hipotético.

**Building block** é uma capacidade consumida por contrato explícito, sem acoplamento de código em tempo de compilação e implantada de forma independente. Aqui, nenhum bloco importa código de outro.

## Os blocos

| Bloco | O que faz | Forma de operar | Contrato | Terraform |
| :---- | :---- | :---- | :---- | :---- |
| [catalogo](blocos/catalogo/README.md) | descreve cada bloco para pessoas e para agentes de IA | serviço de rede | OpenAPI, MCP e JSON Schema | não |
| [ingestao](blocos/ingestao/README.md) | lê vários tópicos, converte cada formato para o do produto, chama o produto e publica a resposta | componente acoplado em tempo de execução, um por produto | AsyncAPI, OpenAPI e JSON Schema | sim |
| [idempotencia](blocos/idempotencia/README.md) | diz se uma chave já foi processada | serviço de rede | OpenAPI | sim |
| [distribuidor](blocos/distribuidor/README.md) | publica uma projeção de cada evento em vários tópicos | orientado a eventos | AsyncAPI e JSON Schema | não |
| [comunicacao](blocos/comunicacao/README.md) | escolhe o modelo de texto, preenche por canal e publica o pedido de envio | orientado a eventos | AsyncAPI e JSON Schema | não |

O README de cada bloco diz como ele falha e o que o consumidor faz.

## As ferramentas, que não são blocos

| Ferramenta | Para quê |
| :---- | :---- |
| [transporte-local](ferramentas/transporte-local/README.md) | tópicos sobre HTTP com SQLite, para rodar tudo sem broker |
| [ponte-de-transporte](ferramentas/ponte-de-transporte/README.md) | o mesmo contrato sobre tópico e filas de um emulador local de nuvem |
| [verificador](ferramentas/verificador/README.md) | confere se cada bloco obedece às convenções, inclusive a de não importar código de outro |

## O que não virou bloco

Um bloco a mais é um processo a mais para operar, um contrato a mais para versionar e um ponto a mais em que o risco se concentra. Por esse preço, ficaram de fora:

- **conversor de formato e publicador por destino:** são configuração da `ingestao` e do `distribuidor`. Como serviços, somariam uma chamada de rede ou repetiriam o mesmo código com outro nome;
- **enriquecedor técnico:** o carimbo de rastro só faz sentido na entrada, dentro da `ingestao`;
- **biblioteca comum de transporte e log:** acoplaria todos os blocos em tempo de compilação. O preço aceito é código repetido;
- **envio real de SMS, WhatsApp e e-mail:** depende de provedor e de credencial.

A lista completa, com os motivos, está em [docs/ARQUITETURA.md](docs/ARQUITETURA.md), seção 4. Você cortaria mais algum?

## Veja funcionando em cinco minutos

Precisa só de Python 3.11 ou mais novo. Na raiz do repositório, com a resposta de referência no lugar da sua:

```
python executar/subir.py --decisao desafio/solucao-de-referencia/decisao.py
```

Quando aparecer `Tudo pronto. Ctrl+C encerra.`, abra outro terminal na raiz:

```
python executar/publicar_exemplos.py
```

```
pedidos.canal-a: 5 eventos publicados
pedidos.canal-b: 6 eventos publicados
pedidos.canal-c: 6 eventos publicados
```

Espere alguns segundos e abra `http://127.0.0.1:8090/v1/topicos` no navegador. O campo `mensagens` mostra o caminho dos 17 eventos:

| Tópico | Mensagens | O que são |
| :---- | :---- | :---- |
| `analises.decididas` | 15 | as decisões do produto |
| `contabil.lancamentos` | 7 | só os pedidos aceitos |
| `analitico.saida` | 15 | todas as decisões |
| `comunicacoes.envios` | 21 | um pedido de envio por canal da pessoa |

Entraram 17 eventos e saíram 15 decisões. Uma das mensagens aparece em `mortas`, no `pedidos.canal-b`. O que terá acontecido com a outra?

Encerre com Ctrl+C no primeiro terminal. Se uma porta já estiver em uso, acrescente `--portas-livres` ao primeiro comando e passe ao segundo o endereço que ele mostrar para o transporte, em `--transporte-url`.

A prova automática do mesmo fluxo sobe e encerra o próprio ambiente:

```
$ python desafio/aceite --decisao desafio/solucao-de-referencia/decisao.py
ok: critérios 7 a 14, fluxo completo
aceite passou
```

## O desafio

Escreva a função que aceita ou recusa um pedido. O resto do fluxo já está de pé, e no fim você conta o que não precisou escrever e o que passou a operar. Comece por [desafio/README.md](desafio/README.md). Para fazer com um agente de IA, veja [desafio/PROMPT-PARA-AGENTE.md](desafio/PROMPT-PARA-AGENTE.md).

## O catálogo e o servidor MCP

Antes de escrever uma capacidade, pergunte se ela existe. Em `blocos/catalogo`:

```
python -m catalogo
python -m catalogo mcp
```

O primeiro comando responde por HTTP, por exemplo em `http://127.0.0.1:8100/v1/blocos?busca=duplicidade`. O segundo é um servidor MCP sobre stdio, iniciado pela aplicação cliente do agente, com três ferramentas de leitura: `buscar_blocos`, `descrever_bloco` e `obter_contrato`. Ele foi testado com um cliente próprio, e não com uma aplicação cliente real.

## Os dois transportes

Os blocos conhecem só o [contrato do transporte](docs/CONTRATO-DO-TRANSPORTE.md). Duas ferramentas o cumprem:

- `transporte-local`, o padrão, sem nenhuma dependência;
- `ponte-de-transporte`, que precisa de `boto3` e de um emulador em `localhost`. Ela recusa qualquer outro endereço.

A troca não muda nenhum bloco. O README da ponte traz o comando e as diferenças entre as duas.

## O que o Terraform prova e o que não prova

`ingestao` e `idempotencia` trazem um módulo com o que precisariam fora do modo local. Ele foi aplicado e removido só no emulador, e o README de cada bloco registra os passos.

- **Prova** que os recursos são criados e ligados entre si no emulador.
- **Não prova** permissão, custo nem comportamento de produção. O emulador não cobra política de acesso.
- Nenhuma linha dos blocos usa o que os módulos criam. Falta escrever os adaptadores.

Depender de um provedor é exceção, com motivo e custo de saída no `terraform/EXCECAO.md` de cada um.

## Como rodar os testes

Na raiz:

```
python testar.py
python -m unittest test_testar
```

O primeiro roda os testes de todas as pastas, e o segundo testa o próprio script. Para conferir as convenções, em `ferramentas/verificador`:

```
python -m verificador
```

Sem violação, ele não escreve nada e sai com código 0.

Rodadas de 30 de dezembro de 2026, no Windows:

| O quê | Python 3.15.3 | Python 3.11 |
| :---- | :---- | :---- |
| `testar.py` | dez pastas, todas `ok` | dez pastas, todas `ok` |
| `test_testar` | 5 testes, `OK` | 5 testes, `OK` |
| `verificador` | nenhuma violação, código 0 | nenhuma violação, código 0 |
| subida e exemplos de "Veja funcionando", com `--portas-livres` | as contagens da tabela | não rodado |
| aceite com a solução de referência e `--com-falhas` | critérios 7 a 20, `aceite passou` | critérios 7 a 20, `aceite passou` |

Um `ok` não quer dizer que todos os testes rodaram. Sem `boto3` e um emulador no ar, 30 dos 34 testes da `ponte-de-transporte` são pulados, e `testar.py` mostra o número ao lado do `ok`.

Não corte a suíte da `ponte-de-transporte`: com `boto3` e emulador, ela leva cerca de 190 segundos, e um limite de tempo precisa de folga, com 400 segundos ou mais. O corte encerra o processo da ponte antes do `unittest`, e o teste em curso aparece como `ERROR` sem ter defeito; foi o que aconteceu em uma rodada cortada aos 100 segundos. Sem corte, 12 suítes ao mesmo tempo passaram, com 34 testes cada. O corte também deixa no emulador filas e tópicos com nome começado por `ponte-teste-`.

## Limites

- Nada aqui está em produção nem foi feito para ir direto para lá.
- Não há autenticação entre os processos. Por padrão, tudo escuta só em `127.0.0.1`.
- Os canais são simulados: o fluxo termina no pedido de envio, e nenhuma mensagem sai.
- Não houve teste de carga.
- Em Linux, só houve rodadas em contêiner `python:3.11-slim` (Python 3.11.18) sobre WSL2, em 30 de dezembro de 2026, com o código copiado para dentro dele. Passaram `testar.py`, `test_testar`, o `verificador`, o aceite com a solução de referência, com e sem `--com-falhas`, a subida com os exemplos, o encerramento por Ctrl+C e a etapa 7 do desafio. Contra o esqueleto, o aceite falhou, como deve. Sem `boto3` nem emulador, 30 dos 34 testes da `ponte-de-transporte` foram pulados: a ponte contra o emulador não foi testada em Linux.
- Uma mensagem pode ser entregue mais de uma vez, e quem lê um tópico precisa descartar `id` repetido.

## Licença

A definir pelo autor.
