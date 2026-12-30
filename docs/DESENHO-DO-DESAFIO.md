# Desenho do desafio

Este é o desenho do desafio que fecha o livro, como foi construído. Ele diz o que o produto faz, como usa cada bloco, o que o leitor escreve e como se sabe que ficou pronto. O enunciado, com os comandos e as etapas, é `desafio/README.md`.

Quem mantém `desafio/` também é dono de `executar/` e dos arquivos da raiz (`docs/ARQUITETURA.md`, seção 7.11), e faz as conferências de integração que dependem de todas as pastas.

## 1. O cenário

O cenário é hipotético. Uma empresa precisa de um produto novo que analise pedidos e aceite ou recuse cada um. Os pedidos chegam por vários tópicos, cada um com o formato de `data` do sistema que o publica. Cada decisão precisa chegar à contabilidade, à área analítica e à pessoa interessada, por SMS, WhatsApp ou e-mail.

O fluxo tem nove etapas. Oito são capacidade transversal e já existem como bloco. Uma é negócio.

## 2. O que o leitor escreve

Uma função, em `desafio/esqueleto/produto/decisao.py`, e o teste dela:

```python
@dataclass(frozen=True)
class Decisao:
    aceito: bool
    motivo: str

def decidir(pedido: dict) -> Decisao:
    """Recebe o pedido já no formato do domínio e devolve aceito ou recusado, com o motivo."""
```

- `pedido` é o `data` do evento `exemplo.analise.solicitada.v1`: `identificador`, `valor_centavos`, `canal_origem` e `contato`. O formato está em `docs/EVENTOS-DO-DESAFIO.md`, seção 1.
- `Decisao` tem dois campos: `aceito`, verdadeiro ou falso, e `motivo`, um texto curto, de 1 a 200 caracteres, sem dado pessoal. A classe vem pronta no arquivo.
- A função não lê tópico, não publica, não conhece HTTP nem o formato de nenhuma origem. Não tem efeito colateral: o mesmo pedido leva à mesma decisão.

A regra está em `desafio/REGRAS.md`, com a ordem e o texto exato de cada motivo, e é ela que a prova de aceite confere. O leitor pode trocá-la; nesse caso, muda também `desafio/aceite/esperado.py`. O que está em jogo não é a regra: é quanto do produto ficou por escrever.

As configurações da `ingestao`, do `distribuidor` e da `comunicacao` vêm completas em `desafio/esqueleto/configuracao/`. O leitor as lê e só as muda nas extensões do README do desafio.

## 3. O que já vem pronto

```
desafio/
  README.md                     o enunciado
  REGRAS.md                     as regras da decisao
  PROMPT-PARA-AGENTE.md         o enunciado para quem usa agente de IA
  esqueleto/
    produto/
      __init__.py
      __main__.py
      decisao.py                a classe Decisao e a funcao que o leitor escreve, com a assinatura e sem corpo
      servidor.py               recebe o evento por HTTP, chama decidir e devolve a resposta
    configuracao/
      ingestao.json             as tres entradas
      distribuidor.json         os destinos contabil e analitico
      comunicacao.json          uma regra por decisao
      modelos/                  analise-aceita/ e analise-recusada/
  solucao-de-referencia/
    decisao.py                  uma resposta
    test_decisao.py             os testes dela
  exemplos/                     pedidos-canal-a.json, pedidos-canal-b.json e pedidos-canal-c.json, ja no envelope
  aceite/
    __main__.py
    esperado.py                 o que cada exemplo deve gerar
    fluxo.py                    criterios 7 a 14
    falhas.py                   criterios 15 a 20
  testes/
    test_aceite.py              roda o aceite com a solucao, sem a regra e com regra errada
    test_exemplos.py            confere exemplos, configuracoes e modelos
    test_fronteira.py           confere, pelos imports, que produto/ nao usa codigo de bloco nem de ferramenta
    test_servidor.py            testes do servidor do produto
executar/
  ambiente.py                   a parte importavel: inicia, para e religa cada processo
  subir.py                      sobe tudo e fica de pe ate Ctrl+C
  publicar_exemplos.py          publica os eventos de exemplo nos topicos de entrada
```

### O servidor do produto

O `servidor.py` é código do produto que vem pronto, e não building block. Ele tem poucas dezenas de linhas e cumpre `blocos/ingestao/contrato/destino.openapi.json`:

| Situação | Resposta |
| :---- | :---- |
| `POST /v1/eventos` com evento cujo `data` segue o esquema do pedido | chama `decidir(data)` e responde `200` com o objeto de `docs/EVENTOS-DO-DESAFIO.md`, seção 2: os campos do pedido, mais `decisao` e `motivo` |
| corpo que não é JSON | `400` |
| corpo acima de 1 MiB | `413` |
| rota inexistente | `404` |
| envelope inválido, ou `data` ausente ou fora do esquema do pedido | `422`; a `ingestao` manda a mensagem para as mortas |
| `decidir` lança exceção, devolve algo que não é `Decisao` ou devolve `Decisao` com campo inválido | `500`; a `ingestao` tenta de novo mais tarde. Se a exceção é `NotImplementedError`, o `type` é `urn:produto:erro:regra-nao-escrita` e o `detail` traz o texto dela |
| `GET /saude` | `200`, no formato de `docs/ARQUITETURA.md`, seção 7.5, com `bloco` igual a `produto` |

A conversão de `Decisao` para o evento é do servidor: `aceito` verdadeiro vira `decisao` igual a `"aceito"`, falso vira `"recusado"`, e `motivo` é copiado. O servidor segue as convenções de processo de `docs/ARQUITETURA.md`, seção 7.7: porta em `PRODUTO_PORTA`, com padrão 8200, linha de anúncio no stderr e código 3 se a porta está ocupada.

O desafio declara esse arquivo como parte do produto para não fingir que o leitor escreve só uma função: ele escreve só a função, e recebe pronta a ligação dela com o mundo.

### Os scripts de apoio

Os scripts ficam em `executar/`. Iniciam os processos com `python -m`, sem importar código dos blocos, e falam com o transporte por HTTP. A lista de opções está em `executar/README.md`.

`ambiente.py`, usado por `subir.py` e pelo aceite, inicia os processos nesta ordem e, em cada passo, espera a linha de anúncio e depois `pronto` verdadeiro em `/saude`, antes de seguir:

1. `transporte-local`;
2. as assinaturas de conferência: o script cria, por `PUT`, a assinatura `conferencia` em `contabil.lancamentos`, `analitico.saida` e `comunicacoes.envios`. Ele faz o papel dos sistemas que leem as saídas, e sem isso os blocos recusariam publicar em tópico sem assinante;
3. `idempotencia` e `catalogo`;
4. `distribuidor` e `comunicacao`, que leem `analises.decididas`;
5. o produto;
6. `ingestao`, por último, porque é ela que publica em `analises.decididas`.

A ordem cumpre `docs/CONTRATO-DO-TRANSPORTE.md`, seção 3: quem lê um tópico fica pronto antes de quem publica nele.

- Sem argumentos, `subir.py` usa as portas padrão, para o leitor achar cada processo onde a documentação diz. Com `--portas-livres`, usa portas livres.
- O desafio é sempre copiado para uma pasta temporária, com os endereços da configuração ajustados. Mudança em `decisao.py` ou na configuração só vale depois de encerrar e subir de novo.
- `Ambiente` tem `iniciar` e `parar` por nome. O aceite os usa para derrubar e religar um processo.
- Ao terminar, encerra todos os processos que iniciou. Se `subir.py` é encerrado à força, os filhos podem continuar de pé.

`publicar_exemplos.py` publica os arquivos de `exemplos/` nos três tópicos de entrada. Os eventos de exemplo já estão no envelope CloudEvents; o que muda de um tópico para outro é o formato de `data`.

### A prova de aceite

`python desafio/aceite` importa `executar/ambiente.py`, sobe o próprio ambiente em portas livres e confere o que o leitor escreveu no esqueleto.

| Opção | Efeito |
| :---- | :---- |
| `--decisao ARQUIVO` | confere outro arquivo no lugar de `decisao.py` |
| `--com-falhas` | acrescenta os critérios 15 a 20 |
| `--transporte-url URL` | usa um transporte já de pé, como a `ponte-de-transporte`; não combina com `--com-falhas` |

## 4. Como o produto usa cada bloco

| Bloco | Papel no produto | O que o leitor faz |
| :---- | :---- | :---- |
| `catalogo` | É por onde o leitor, ou o agente de IA dele, descobre os outros quatro. | Consulta por HTTP ou liga o servidor MCP na ferramenta de IA que usa |
| `ingestao` | Lê os três tópicos de pedidos, converte para o formato do domínio, carimba controle e rastro, chama o produto e publica a decisão em `analises.decididas`. | Lê a configuração; na extensão A, acrescenta uma entrada |
| `idempotencia` | Impede que um pedido reentregue seja decidido e publicado duas vezes. | Pensa na escolha entre `recusar` e `seguir` para quando o bloco estiver fora; a configuração vem com `recusar` |
| `distribuidor` | Leva cada decisão ao tópico analítico e, se foi aceita, ao contábil. | Lê a configuração |
| `comunicacao` | Transforma cada decisão em pedidos de envio, por canal. | Lê a configuração; nas extensões B e C, muda um texto e acrescenta um canal |
| `transporte-local` | Faz o papel dos tópicos. Ferramenta, e não bloco. | Nada |

O produto não importa nenhum bloco e não conhece o transporte. Fala com um bloco só, a `ingestao`, e por HTTP.

Tópicos do desafio:

| Tópico | Quem publica | Quem lê | Assinatura |
| :---- | :---- | :---- | :---- |
| `pedidos.canal-a`, `pedidos.canal-b`, `pedidos.canal-c` | `publicar_exemplos.py`, no lugar dos sistemas de origem | `ingestao` | `produto-analise` |
| `analises.decididas` | `ingestao`, com a resposta do produto | `distribuidor`, `comunicacao` e, na prova de aceite, o próprio aceite | `distribuidor-analise`, `comunicacao-analise` e `conferencia`, esta criada pelo aceite |
| `contabil.lancamentos` | `distribuidor` | o aceite, ou o leitor | `conferencia` |
| `analitico.saida` | `distribuidor` | o aceite, ou o leitor | `conferencia` |
| `comunicacoes.envios` | `comunicacao` | o aceite, ou o leitor | `conferencia` |

Os eventos e os caminhos usados nas três configurações estão em `docs/EVENTOS-DO-DESAFIO.md`.

## 5. As etapas do desafio

As oito etapas, com os comandos, estão em `desafio/README.md`: perguntar ao catálogo, subir tudo, ver o aceite falhar, ler as regras, escrever o teste e a função, ver o aceite passar, derrubar um bloco e contar as linhas.

As etapas 7 e 8 são as que ligam o exercício ao livro. A 7 mostra o preço do bloco compartilhado, que é o risco concentrado em tempo de execução. A 8 mostra o ganho, e deixa a conta para o leitor fazer com os próprios números.

O que o leitor vê na etapa 7 não depende de quanto tempo o bloco fica parado. Com o produto ou a `idempotencia` fora, a `ingestao` para de ler e sonda a rota de saúde, sem gastar mensagem (`docs/ARQUITETURA.md`, seção 7.4). Cada parada custa uma entrega às mensagens que estavam em mãos naquele instante, e nenhuma às outras. Depois da parada, a leitura volta com uma mensagem por vez, até a primeira confirmação. Isso vale enquanto a própria `ingestao` não reinicia. Se ela reinicia várias vezes com o produto ou a `idempotencia` ainda fora, o lote inteiro pode ir para as mortas, sem nenhuma mensagem ruim: com `max_entregas` 5, o padrão, são quatro reinícios, um por pausa. As condições estão na mesma seção 7.4.

## 6. Critérios de aceite do produto

Função de negócio:

1. `decidir` devolve uma `Decisao` com `aceito` e `motivo` para todo pedido dos exemplos.
2. O mesmo pedido, passado duas vezes, devolve a mesma decisão.
3. `decidir` não importa nada de `blocos/` nem de `ferramentas/`, e não abre arquivo nem conexão.
4. Os testes da função passam, e há ao menos um para pedido aceito e um para recusado. Os da solução estão em `desafio/solucao-de-referencia/test_decisao.py`; os do leitor ficam em `desafio/esqueleto/test_decisao.py`.

Servidor do produto:

5. `POST /v1/eventos` com pedido válido responde 200 com objeto que segue `docs/eventos/exemplo.analise.decidida.v1.schema.json`: `aceito` verdadeiro vira `decisao` `aceito`, e falso, `recusado`.
6. `data` fora do esquema do pedido responde 422, sem chamar `decidir`; exceção em `decidir` responde 500.

Entrada:

7. Os pedidos dos três tópicos, com três formatos de origem, chegam a `decidir` com os mesmos campos.
8. Um pedido sem campo obrigatório não chega a `decidir`: fica nas mensagens mortas da `ingestao`, com motivo.
9. Cada evento que chega ao produto traz `correlacao`, `traceparent`, `origemtopico`, `origemid`, `recebidoem` e `entregas`.

Saídas:

10. Cada pedido válido gera exatamente um evento em `analises.decididas`, com a decisão e o motivo.
11. Cada decisão gera um evento em `analitico.saida`, e o evento não traz o contato da pessoa.
12. Cada decisão aceita gera um evento em `contabil.lancamentos`; decisão recusada não gera.
13. Cada decisão gera, em `comunicacoes.envios`, um evento por canal da regra para o qual a pessoa tem contato, com o texto do modelo preenchido e a versão do modelo.
14. Todo evento de saída de um mesmo pedido traz a mesma `correlacao` do evento que chegou ao produto.

Repetição e falha, conferidas com `--com-falhas`. O aceite usa pausa e prazos de fração de segundo na configuração, para não depender de espera longa:

15. O mesmo evento de origem publicado duas vezes gera uma decisão só, enquanto a `idempotencia` está de pé.
16. Com a `idempotencia` parada e `se_indisponivel` em `recusar`, nenhum pedido é decidido; ao religar, os pedidos pendentes são decididos, nenhum fica nas mortas e nenhum se perde.
17. Com o produto parado, os pedidos ficam no transporte; ao religar, são decididos, e nenhum fica nas mortas.
18. Com o `distribuidor` parado, as decisões e as comunicações continuam saindo; ao religar, contábil e analítico recebem o que faltou.
19. Com `decidir` lançando exceção para um pedido, esse pedido termina nas mensagens mortas depois do limite de entregas, e os outros são decididos.
20. A `ingestao` iniciada antes de haver qualquer assinatura em `analises.decididas` não dá decisão por publicada: ela recusa publicar sem assinante, e as decisões saem quando o primeiro leitor assina, se isso acontecer antes do limite de entregas. O critério não garante mais do que isso: o contrato do transporte manda recusar quando não há nenhum assinante, e não quando falta um deles. O leitor que assina depois do primeiro não recebe o que já foi publicado. A decisão só não se perde para nenhum leitor se todos já criaram a assinatura antes da publicação, e quem cuida disso é a ordem de subida.

Fronteira e integração:

21. Nenhum arquivo de `desafio/esqueleto/produto/` importa módulo que não seja da biblioteca padrão ou do próprio pacote `produto`. O teste `test_fronteira.py` confere isso lendo os imports, sem depender do `verificador`, que só olha `blocos/`.
22. O `verificador` passa na raiz do repositório. É conferência de integração, registrada no README da raiz.
23. `python testar.py` e `py -3.11 testar.py`, na raiz, passam. O README da raiz registra as duas rodadas.

## 7. O que o desafio não cobre

- Envio real de SMS, WhatsApp ou e-mail. O fluxo termina no tópico de comunicações.
- Broker real e nuvem. O desafio roda no transporte local. A `ponte-de-transporte` troca o transporte por tópico e filas de um emulador, sem mudar os blocos. Os módulos Terraform mostram o que mudaria; são aplicados só no emulador local, e nenhum código do fluxo usa o que eles criam.
- Autenticação entre os processos.
- Volume. Nenhum bloco foi medido sob carga, e o desafio não pede isso.
- A qualidade da regra de negócio. Ela é do leitor.
