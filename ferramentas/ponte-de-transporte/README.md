# ponte-de-transporte

Cumpre o [contrato do transporte](../../docs/CONTRATO-DO-TRANSPORTE.md) sobre tópico (SNS) e filas (SQS), no lugar do `transporte-local`. Os blocos continuam falando o mesmo HTTP: muda só quem está do outro lado.

É ferramenta de demonstração, e não building block. É também a peça com dependência externa; o motivo e o custo de saída estão em [EXCECAO.md](EXCECAO.md).

## Só fala com o emulador

- `PONTE_ENDPOINT` aceita apenas `localhost`, `127.0.0.1` ou `[::1]`. Qualquer outro endereço encerra o processo com código 2, antes de criar cliente ou abrir porta.
- O host é conferido de novo em cada pedido, no momento do envio.
- A credencial é fictícia e fixa. O processo ignora credencial, perfil e proxy do ambiente.

Não há opção que desligue essas travas.

## Como rodar

Precisa de Python 3.11 ou mais novo e de um emulador com SNS e SQS em `http://localhost:4566`. A partir desta pasta:

```
python -m pip install -r requirements.txt
python -m ponte_de_transporte
```

A porta padrão é a mesma do `transporte-local`, porque uma peça substitui a outra. As duas não rodam juntas na mesma porta.

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `PONTE_PORTA` | `8090` | porta HTTP; `0` pede uma porta livre, informada na linha de anúncio |
| `PONTE_HOST` | `127.0.0.1` | interface em que a ponte escuta; ela não autentica |
| `PONTE_ENDPOINT` | `http://localhost:4566` | endereço do emulador |
| `PONTE_PREFIXO` | `ponte` | começo do nome de todo recurso criado; até 30 letras minúsculas, números ou hífens. Duas pontes com o mesmo prefixo veem os mesmos recursos, e um prefixo não pode ser o começo de outro seguido de hífen |

| Código de saída | Motivo |
| :---- | :---- |
| 1 | `boto3` não instalado |
| 2 | configuração inválida ou endereço externo |
| 3 | não conseguiu abrir a porta |

## Exemplo

Saída real de 29/12/2026, com Python 3.15.3 no Windows, depois de assinar com `{"max_entregas": 3, "visibilidade_segundos": 5}`:

```
POST /v1/topicos/exemplo.pedidos/mensagens
202 {"topico": "exemplo.pedidos", "posicao": 1798598458928783, "assinaturas": 1}

POST /v1/topicos/exemplo.pedidos/assinaturas/faturamento/leituras
200 {"mensagens": [{"recibo": "r-e358221cafac4c7fb5418570dbb4c3cd", "entregas": 1, "evento": {"specversion": "1.0", "id": "a-778", "source": "urn:teste", "type": "exemplo.teste.feito.v1", "data": {"texto": "ação"}}}]}

POST /v1/topicos/exemplo.pedidos/assinaturas/faturamento/rejeicoes
200 {"rejeitados": ["r-e358221cafac4c7fb5418570dbb4c3cd"], "desconhecidos": []}
```

## Equivalência com o transporte-local

`testes/test_equivalencia.py` faz a mesma sequência de chamadas HTTP contra os dois processos e compara status e corpo, uma a uma. Ela passa por todas as rotas e pelas recusas de validação. Antes de comparar, só o que o contrato deixa livre vira rótulo: o recibo, a `posicao` e o instante da morte. `bloco` e `versao`, no `/saude`, ficam de fora. As diferenças da próxima seção também ficam fora da sequência.

O aceite do desafio também aceita a ponte no lugar do `transporte-local`, sem mudança em nenhum bloco. Com a ponte de pé, a partir de `desafio/`:

```
python aceite --decisao solucao-de-referencia/decisao.py --transporte-url http://127.0.0.1:8090
```

Saída real de 29/12/2026, com a ponte em porta livre e Python 3.15.3 no Windows:

```
ok: critérios 7 a 14, fluxo completo
aceite passou
```

O aceite não apaga o que criou no emulador. Use um `PONTE_PREFIXO` só para ele. Os cenários de `--com-falhas` sobem o próprio transporte e não rodam sobre a ponte.

## Diferenças em relação ao transporte-local

| Assunto | Nesta ponte | Efeito para quem consome |
| :---- | :---- | :---- |
| Tamanho do evento | até 255 KiB, e não 256: o emulador recusou a publicação de um evento de 256 KiB, porque a posição viaja junto como atributo | evento entre 255 e 256 KiB recebe `413` |
| Frações de segundo | visibilidade e atraso sobem para o segundo inteiro; o `PUT` devolve o valor em vigor | a mensagem volta um pouco mais tarde do que o pedido |
| Recibos | vivem na memória da ponte | depois de reiniciar, todo recibo antigo volta em `desconhecidos`, e a mensagem é entregue de novo no fim do prazo |
| Mais de uma ponte | leem as mesmas filas, mas não dividem recibos, e cada uma guarda em memória os parâmetros da assinatura | confirme na mesma ponte em que leu; mudança de `max_entregas` só chega à outra quando ela reinicia |
| Leitura que falha | o provedor conta a entrega ao ler. Se o leitor sai durante a espera, a ponte devolve a mensagem na hora, mas não desfaz a contagem; se a conexão cai já no envio da resposta, a mensagem só volta no fim do prazo | a mensagem volta com uma entrega a mais; use `max_entregas` com folga |
| Leitura sem espera | o provedor pode responder vazio havendo mensagem | leia de novo, ou use `espera_segundos` de 1 ou mais |
| Contagem na publicação | consultada antes de publicar | uma assinatura criada nesse instante pode receber a cópia com a resposta dizendo zero; quem publica de novo gera repetição |
| Tópico sem assinatura | a mensagem é descartada, e não guardada | nenhum: nos dois casos ninguém a recebe |
| `posicao` | cresce a cada publicação, mas não é sequencial | serve para ordenar e reenviar, não para contar mensagens |
| Validade | o provedor apaga mensagem com mais de 14 dias, **inclusive a morta** | reenvie ou copie as mortas antes disso; o contrato diz que elas não expiram |
| Limite de entregas | aplicado pela ponte na leitura seguinte | a mensagem esgotada só aparece nas mortas depois que alguém lê; quem lê a fila sem a ponte não tem limite |
| Ida para as mortas | grava na fila de mortas e depois apaga a original | uma falha entre os dois passos deixa a mensagem nos dois lugares; ela não se perde. Se a rejeição for repetida, a lista mostra uma morta só e o reenvio devolve uma só, mas o `/saude` conta as duas cópias |
| Listar e reenviar mortas | a ponte retém as mortas, responde e as devolve | leva ao menos 1 segundo quando a lista cabe em `max`; com mais mortas que `max`, não garante trazer as mais antigas; se a ponte cair no meio, elas somem da lista por até 60 segundos |
| Contagens do `/saude` | são aproximadas no provedor | servem para acompanhar, não para conferir número exato |
| `mensagens` em `/v1/topicos` | conta desde que a ponte subiu | zera no reinício |

## Como falha e o que o consumidor faz

Como o `transporte-local`, a ponte é dependência comum de todos os blocos: se ela ou o provedor param, a troca de eventos para para todos. O isolamento fica do lado de quem usa.

| Falha | O que acontece | O que o consumidor faz |
| :---- | :---- | :---- |
| Ponte fora do ar | conexão recusada | Tenta de novo com pausa crescente |
| Emulador fora do ar | operações respondem `500 falha-interna`; `/saude` responde `503`, com `pronto` falso se ele nunca respondeu. A ponte não encerra e volta sozinha | Igual a ponte fora do ar |
| Falha no meio da publicação | a mensagem pode ter sido aceita ou não | Publica de novo com o mesmo `id`. Quem lê trata a repetição |
| O provedor recusa uma operação | a operação responde `500`, e o log traz o código do provedor, sem o conteúdo do evento | Igual ao emulador fora do ar. O recibo continua valendo até o fim do prazo |
| Falha ao levar uma mensagem esgotada para as mortas | a leitura entrega as outras do lote, o log traz um `aviso`, e a esgotada volta à fila no fim do prazo de visibilidade | Nada. Uma leitura seguinte tenta de novo; a contagem gravada na morta inclui as tentativas que falharam |
| Gravação lenta no provedor, com esgotadas e boas na mesma leitura | o prazo das boas corre enquanto as esgotadas são levadas para as mortas; uma boa pode chegar com o recibo vencido, repetida, ou ir para as mortas | Veja "Esgotadas e boas na mesma leitura", abaixo |
| Falha no meio da assinatura | o `PUT` responde `500`. Se a assinatura ainda não existia, a leitura continua em `404` | Repete o `PUT`, que completa o que faltou |
| Falha ao confirmar vários recibos | responde `500`, e parte pode ter sido confirmada | Repete o pedido; os já confirmados voltam em `desconhecidos` |
| Recursos apagados ou emulador reiniciado sem persistência | leitura e confirmação respondem `404` | Assina de novo. As mensagens não voltam |

### Esgotadas e boas na mesma leitura

A ponte leva as esgotadas para as mortas uma a uma, dentro da leitura, com duas operações no provedor para cada, e só depois responde. O prazo de visibilidade das boas começa quando o lote chega. Há problema quando o número de esgotadas, vezes o tempo das duas operações, somado ao trabalho de quem lê até confirmar, passa de `visibilidade_segundos`.

Medido no emulador, com visibilidade de 4 segundos, quatro esgotadas e uma boa no lote, e atraso posto em cada operação:

| Atraso por operação | `max_entregas` | O que aconteceu com a boa |
| :---- | :---- | :---- |
| nenhum, ou 0,25 s | 2 | confirmada na primeira entrega |
| 0,4 s, e quem lê trabalha 1,5 s | 2 | o recibo volta em `desconhecidos`; a leitura seguinte a entrega de novo, e ela é confirmada |
| 0,8 s | 2 | vem duas vezes na mesma resposta; o primeiro recibo é desconhecido, e o segundo confirma |
| 0,8 s | 1 | vem com o recibo vencido e já está nas mortas |
| 0,8 s, e quem lê desiste aos 3 s | 2 | vai para as mortas na leitura seguinte, sem ter chegado a ninguém |

A boa não some: fica nas mortas, com o motivo `limite de entregas`. Com visibilidade de 30 segundos e nove esgotadas em um lote de dez, a conta dá cerca de 1,7 s por operação para o prazo vencer dentro da leitura; isso é cálculo, e não medição. Com `max_entregas` 5, com os blocos no papel de quem lê e no provedor real, nada disso foi testado.

O código fica assim nesta versão. Quem lê pode:

- ler com `max` igual a 1, que dá a cada mensagem o próprio prazo, ao preço de mais leituras. No teste, a boa foi confirmada;
- aumentar `visibilidade_segundos`, para o prazo cobrir a conta acima;
- evitar `max_entregas` 1 e 2, tratar `desconhecidos` como aviso de repetição e descartar `id` repetido;
- olhar as mortas com motivo `limite de entregas` e reenviar as boas.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Os testes do caminho principal usam o emulador, com prefixo aleatório, e apagam o que criaram. Sem o emulador ou sem o `boto3`, eles se pulam com mensagem. Os da recusa de endereço externo rodam sempre.

Com o emulador, a suíte leva cerca de 190 segundos. Não a corte: um limite de tempo precisa de 400 segundos ou mais. O corte encerra a ponte antes do `unittest`, faz o teste em curso registrar `ERROR` e deixa filas e tópicos `ponte-teste-*` no emulador.

Rodadas de 30/12/2026, no Windows:

| Python | `boto3` | Testes | Resultado |
| :---- | :---- | :---- | :---- |
| 3.15.3 | 1.45.10 | 34 | `OK` |
| 3.11.9 | 1.45.10, em ambiente virtual | 34 | `OK` |
| 3.11.9 | não instalado | 34 | `OK (skipped=30)` |

Em Linux, em contêiner `python:3.11-slim` sem `boto3` nem emulador, só 4 dos 34 testes rodaram, e passaram; os outros 30 foram pulados. O [README da raiz](../../README.md) diz o que mais foi rodado lá. A ponte não foi rodada contra o provedor real. A queda do emulador e o erro do provedor são simulados por um intermediário entre a ponte e ele (`testes/desvio.py`); o emulador em si não foi parado. A validade de 14 dias não foi testada: o que a tabela diz sobre ela vem da configuração da fila e do comportamento conhecido do provedor.
