# Desafio: um produto novo, uma função

O cenário é hipotético. Uma empresa precisa de um produto que analise pedidos e aceite ou recuse cada um. Os pedidos chegam por três tópicos, cada um com o formato do sistema que o publica. Cada decisão precisa chegar à contabilidade, se foi aceita, à área analítica e à pessoa interessada, por SMS, WhatsApp ou e-mail.

Quanto disso é código do seu produto?

## O que você escreve e o que já vem pronto

Você escreve uma função, `decidir`, em `esqueleto/produto/decisao.py`, e o teste dela.

| Já vem pronto | Onde |
| :---- | :---- |
| leitura dos tópicos, repetição, entrega às outras áreas, mensagem para a pessoa e catálogo | `blocos/`, na raiz do repositório |
| a configuração dos blocos para este produto e os modelos de mensagem | `esqueleto/configuracao/` |
| o servidor que recebe o evento por HTTP e chama `decidir` | `esqueleto/produto/servidor.py` |
| eventos de exemplo e a prova de ponta a ponta | `exemplos/` e `aceite/` |

O servidor é código do produto, e não building block. Ele veio pronto para você, mas alguém o escreveu e alguém o mantém.

## Antes de começar

Python 3.11 ou mais novo, sem instalar mais nada. Os comandos partem da raiz do repositório, salvo quando o texto diz outra pasta. Se `python` não existir no seu sistema, use `python3`.

## As etapas

### 1. Pergunte ao catálogo

Antes de abrir a pasta `blocos/`, liste o que o cenário pede e procure cada item. Em `blocos/catalogo`:

```
python -m catalogo
```

No navegador, abra `http://127.0.0.1:8100/v1/blocos?busca=topico` e troque a palavra: `duplicado`, `mensagem`, `contabil`. A busca por `topico` devolve `distribuidor` e `ingestao`; a busca por `fila` não devolve nada. Encerre com Ctrl+C antes de seguir, porque a próxima etapa usa a mesma porta.

Para fazer esta etapa com um agente de IA, veja [PROMPT-PARA-AGENTE.md](PROMPT-PARA-AGENTE.md).

### 2. Suba tudo

```
$ python executar/subir.py
transporte-local  http://127.0.0.1:8090
idempotencia      http://127.0.0.1:8120
catalogo          http://127.0.0.1:8100
distribuidor      http://127.0.0.1:8130
comunicacao       http://127.0.0.1:8140
produto           http://127.0.0.1:8200
ingestao          http://127.0.0.1:8110
Tudo pronto. Ctrl+C encerra.
```

São sete processos para uma função. Cada endereço responde em `/saude`. Olhe e encerre.

Encerre com Ctrl+C. Se o `subir.py` for morto de outro jeito, os outros processos podem continuar de pé, e a próxima subida avisa que a porta está em uso. Encerre os que sobraram ou use `--portas-livres`.

Os exemplos dos README dos blocos e das ferramentas usam estas mesmas portas. Se você os rodar com o desafio de pé, os eventos deles entram nas contagens das próximas etapas.

### 3. Veja o aceite falhar

```
$ python desafio/aceite
aceite falhou: falta escrever a função decidir, no arquivo desafio/esqueleto/produto/decisao.py
```

O aceite sobe o próprio ambiente, em portas livres.

### 4. Leia as regras

Estão em [REGRAS.md](REGRAS.md), com a ordem e o texto exato de cada motivo.

### 5. Escreva o teste e depois a função

Um começo, em `desafio/esqueleto/test_decisao.py`:

```python
import unittest

from produto.decisao import Decisao, decidir


class TestDecidir(unittest.TestCase):
    def test_recusa_valor_zerado(self):
        pedido = {"identificador": "pedido-0001", "valor_centavos": 0, "canal_origem": "canal-a",
                  "contato": {"email": "pessoa@example.com", "telefone": None}}
        self.assertEqual(decidir(pedido), Decisao(aceito=False, motivo="valor zerado"))
```

Em `desafio/esqueleto`, `python -m unittest test_decisao` falha até a função existir. Quais casos faltam? Os limites exatos costumam ensinar mais do que os valores do meio.

`testes/test_fronteira.py` lê o código de `decisao.py` e recusa `open` e a importação de qualquer módulo que não seja de cálculo, como `re`, `decimal` e `datetime`. A leitura pega o descuido, e não quem quer burlar.

### 6. Veja passar

```
$ python desafio/aceite
ok: critérios 7 a 14, fluxo completo
aceite passou
```

Os números são os dos critérios em [docs/DESENHO-DO-DESAFIO.md](../docs/DESENHO-DO-DESAFIO.md), seção 6. Com `--com-falhas`, o aceite confere também a repetição, as paradas e a exceção.

Se quiser comparar, há uma resposta em `solucao-de-referencia/`. Para conferir outro arquivo sem mexer no esqueleto, use `--decisao ARQUIVO`.

### 7. Derrube um bloco

Encerre o que estiver de pé. Em `executar/`, abra o `python` e cole:

```python
from pathlib import Path
from ambiente import Ambiente, chamar
from publicar_exemplos import publicar
ambiente = Ambiente(Path("../desafio/esqueleto"), portas_livres=False).__enter__()
transporte = ambiente.enderecos["transporte-local"]
def ler(topico):
    rota = f"{transporte}/v1/topicos/{topico}/assinaturas/conferencia/leituras"
    return [m["evento"]["data"] for m in chamar("POST", rota, {"max": 100})["mensagens"]]

ambiente.parar("distribuidor")
publicar("../desafio/exemplos", transporte)
```

Espere uns dez segundos e continue:

```
>>> len(ler("comunicacoes.envios")), len(ler("contabil.lancamentos")), len(ler("analitico.saida"))
(21, 0, 0)
>>> ambiente.iniciar("distribuidor")
```

Mais alguns segundos:

```
>>> len(ler("contabil.lancamentos")), len(ler("analitico.saida"))
(7, 15)
>>> ambiente.encerrar()
```

As pessoas foram avisadas enquanto a contabilidade não sabia de nada, e depois ela recebeu o que faltava. `ler` não confirma as mensagens: elas voltam a aparecer depois de 30 segundos. Chame `encerrar` antes de fechar o `python`, ou os processos podem continuar de pé.

Abra uma sessão nova e repita com `idempotencia` e com `produto`. Antes de olhar, escreva o que espera ver. Depois compare com a seção sobre falhas do README de cada bloco.

### 8. Conte

Conte as linhas que escreveu. Depois, as que não precisou escrever:

```
$ python -c "from pathlib import Path; print(sum(len(p.read_text(encoding='utf-8').splitlines()) for p in Path('blocos').rglob('*.py') if 'testes' not in p.parts))"
3401
```

O número inclui linhas em branco e comentários, deixa os testes de fora e muda com o repositório. Ele também não é o ganho: alguém escreveu essas linhas, alguém responde por elas, e a sua conta agora tem processos que você opera ou de que depende.

## Três extensões

Nenhuma pede código de infraestrutura. Configuração nova só vale depois de encerrar e subir de novo. Para ver as saídas, use a sessão da etapa 7, sem parar o `distribuidor`.

### A. Um quarto tópico de entrada

Um sistema novo publica em `pedidos.canal-d`, com um formato que você inventa. Acrescente uma entrada a `esqueleto/configuracao/ingestao.json`, com `canal_origem` igual a `canal-d`. Crie os eventos em uma pasta sua, em um arquivo `pedidos-canal-d.json`, porque o aceite confere exatamente o que está em `desafio/exemplos/`. Com tudo de pé, publique:

```
$ python executar/publicar_exemplos.py --exemplos meus-exemplos
pedidos.canal-d: 2 eventos publicados
```

**Pronto quando:**

- cada pedido do canal novo aparece uma vez em `analitico.saida`, com `canal_origem` igual a `canal-d`;
- só os aceitos aparecem em `contabil.lancamentos`;
- `python desafio/aceite` continua passando;
- nenhum arquivo `.py` mudou.

### B. Outro texto para a pessoa

Troque o texto de WhatsApp do pedido aceito, em `esqueleto/configuracao/modelos/analise-aceita/`, e suba a `versao` em `modelo.json`.

**Pronto quando:**

- os envios de WhatsApp em `comunicacoes.envios` trazem o texto novo;
- os envios desse modelo trazem a `versao_modelo` nova;
- `python desafio/aceite` continua passando. O aceite sabe preencher `{{$.identificador}}` e `{{$.motivo}}`; com outro campo no texto, ele acusa diferença.

### C. Mais um canal em uma regra

O pedido recusado avisa por SMS e e-mail. Acrescente `whatsapp` à regra dele em `esqueleto/configuracao/comunicacao.json`. O modelo `analise-recusada` também precisa declarar o canal e ter o texto dele.

**Pronto quando:**

- os exemplos geram 26 envios, e não 21;
- os cinco novos são de WhatsApp, para os pedidos recusados que têm telefone;
- o aceite acusa os cinco como sobra no critério 13, até você mudar o previsto em `aceite/esperado.py`, no método `envios`. O aceite guarda a regra antiga, e mudar a regra passa por ele.

## Perguntas para pensar

- E se um bloco não servisse? Você mudaria a configuração, pediria a mudança ao time responsável, escreveria a sua versão ou mudaria o produto? O que cada caminho custa daqui a um ano?
- Qual destes blocos você não usaria se este fosse o único produto da empresa?
- A `idempotencia` caiu e a configuração diz `recusar`: o fluxo para. Com `seguir`, ele anda e pode repetir uma decisão. Quem deveria escolher, e com que informação?
- Um defeito em uma versão nova do `distribuidor` atinge quantos produtos ao mesmo tempo? O que você exigiria do time responsável antes de depender dele?
- Três mapas de campos em JSON são configuração ou são código em outra linguagem? Quem revisa e quem testa?
- Se a regra tivesse duzentas linhas em vez de dez, a conta da etapa 8 mudaria a favor de quem?

## O que o desafio não cobre

Envio real de mensagem, autenticação entre os processos, volume e broker de produção. O fluxo termina no tópico `comunicacoes.envios` e roda em uma máquina só. As saídas desta página são de 29 de dezembro de 2026, com Python 3.15.3 no Windows. O README da raiz diz o que foi rodado em Linux.
