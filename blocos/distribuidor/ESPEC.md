# ESPEC: distribuidor

Forma: capacidade orientada a eventos. Porta padrão 8130, só para saúde. Sem Terraform.

Leia antes: `docs/ARQUITETURA.md`, seções 7.2 a 7.10, e `docs/CONTRATO-DO-TRANSPORTE.md`. O que está lá vale aqui e não é repetido. O evento usado nos exemplos está em `docs/EVENTOS-DO-DESAFIO.md`, seção 2.

## O que faz

Lê eventos de um tópico de origem e publica, em cada tópico de destino configurado, uma projeção do evento: os campos que aquele destino precisa, no formato que ele espera. No desafio, a origem é o tópico das decisões, e os destinos são o contábil e o analítico.

Para cada evento lido:

1. para cada destino, avalia a condição `quando`, se houver;
2. monta a projeção de todos os destinos que se aplicam;
3. publica em cada um;
4. confirma a mensagem.

A projeção de todos os destinos é montada antes da primeira publicação. Se a montagem de uma falha, nenhuma é publicada. As publicações são feitas uma depois da outra, na ordem da configuração; se uma falha, as anteriores já saíram, e a nova tentativa as repete com o mesmo `id`.

## O que não faz

- Não calcula, não agrega e não junta eventos. Um evento de entrada gera no máximo um evento por destino.
- Não transforma valor. O mapa só move e fixa valores.
- Não conhece o sentido contábil nem analítico dos campos.
- Não garante que todos os destinos recebem o evento no mesmo instante, nem entrega única.
- Não lê de mais de um tópico de origem por processo.

## Descritor

`bloco.json` segue `docs/ARQUITETURA.md`, seção 7.2. `forma` é `capacidade-orientada-a-eventos`, `usa` é vazio, e `contratos`, `proposito` e o mínimo de `palavras_chave` são os da tabela daquela seção.

## Contrato

- `contrato/configuracao.schema.json`: o arquivo de configuração.
- `contrato/asyncapi.json`: o que o bloco lê e o que publica (AsyncAPI 3.0).

### O mapa e a condição

O mapa de cada destino diz como montar o `data` publicado. Cada chave é um campo de destino, e o valor é uma destas quatro formas:

| Forma | Sentido |
| :---- | :---- |
| `"$.identificador"` | caminho obrigatório; se a chave não existe na origem, a projeção falha |
| `{"$caminho": "$.motivo", "$padrao": null}` | caminho opcional; se a chave não existe, vale o padrão |
| `{"$constante": "analise-aceita"}` | valor fixo, de qualquer tipo JSON |
| `{"a": ..., "b": ...}` | objeto aninhado, cujos campos seguem as mesmas quatro formas |

- A notação de caminho é a de `docs/ARQUITETURA.md`, seção 7.3: `$.a.b` lê do `data` de origem, e `@.a`, do envelope de origem.
- As chaves que começam com `$` são reservadas à notação. Nome de campo de destino segue `^[A-Za-z0-9_-]+$`.
- Texto solto como valor é sempre caminho. Para fixar um texto, usa-se `$constante`.
- Chave presente com valor nulo conta como presente: o nulo é copiado, e o padrão não é usado.

É a mesma notação da `ingestao`. O interpretador está repetido aqui de propósito, sem código em comum.

A condição `quando` compara um caminho com um valor, por igualdade:

```json
{ "caminho": "$.decisao", "igual": "aceito" }
```

Não há outra comparação, nem `e`, nem `ou`. Destino sem `quando` recebe todo evento. Caminho ausente conta como condição falsa. A igualdade é a do JSON, com tipo: o texto `"1"` não é igual ao número `1`.

### O evento publicado

É um evento derivado, pela tabela de `docs/ARQUITETURA.md`, seção 7.3. O que é próprio deste bloco:

| Atributo | Valor |
| :---- | :---- |
| `id` | `identificador("projecao", <source da origem>, <id da origem>, <nome do destino>)` |
| `source` | `urn:bloco:distribuidor:<assinatura>` |
| `type` | o `tipo` configurado no destino |
| `time` | o instante da projeção |
| `subject`, `correlacao`, `traceparent`, `duplicidadeverificada` | como na tabela comum |
| `origemtopico`, `origemid` | `origem.topico` e o `id` do evento lido |
| `data` | o resultado do mapa |

### Publicação sem assinante

Vale `docs/CONTRATO-DO-TRANSPORTE.md`, seção 3. Cada destino tem o campo `sem_assinante`, com padrão `recusar`: se o transporte responde `assinaturas` igual a zero, o bloco trata como falha temporária, não confirma a mensagem de origem, rejeita com atraso e entra em pausa. Com `seguir`, considera publicado. Nos dois casos escreve o log de aviso e soma em `sem_assinante`. Resposta sem o campo `assinaturas` conta como publicada.

### Pausa

A pausa é a de `docs/ARQUITETURA.md`, seção 7.4. A única dependência é o transporte, e a sonda é a própria leitura.

Depois de uma falha temporária, e até uma mensagem ser confirmada, o bloco lê com `max` igual a 1. Assim uma mensagem que falha sempre não leva as outras do lote para as mortas: as que estavam no lote perdem só aquela entrega. A proteção tem três limites:

- vale para `max_entregas` de 2 ou mais. Com 1, a rejeição do resto do lote já gasta a única entrega, e todas vão para as mortas;
- vale para uma mensagem ruim. Com várias, intercaladas com boas, cada confirmação devolve a leitura a `leitura.max`, o lote seguinte começa pela próxima ruim, e as boas de trás perdem mais uma entrega. Parte delas pode ir para as mortas sem ter falhado;
- vale enquanto o processo não reinicia. A marca da leitura unitária vive só em memória, e o reinício devolve a leitura a `leitura.max`. Mesmo com uma só ruim, as boas que vêm depois dela no lote vão para as mortas quando há um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: um com `max_entregas` 2, quatro seguidos com 5. Queda durante o tratamento da ruim também conta. Se um destino não aceita nenhuma publicação, os mesmos reinícios levam o lote inteiro para as mortas, sem nenhuma ruim, e `leitura.max` igual a 1 só reduz a perda. O código fica assim nesta versão, porque guardar a marca pediria estado em disco no bloco.

Quem configura reduz o efeito com `leitura.max` igual a 1, com `max_entregas` maior ou com um processo por destino. Contra o reinício com uma ruim no lote, só `leitura.max` igual a 1 evita a perda; `max_entregas` maior só exige mais reinícios.

### Publicação recusada pelo conteúdo

Publicação respondida com 400 ou 413 é rejeição definitiva: o mesmo evento seria recusado de novo. Para não crescer além do limite por causa do escape, a cópia sai em UTF-8, com os acentos como são.

## Configuração

Arquivo JSON, em `--config` ou `DISTRIBUIDOR_CONFIG`. Exemplo:

```json
{
  "assinatura": "distribuidor-exemplo",
  "transporte": { "url": "http://127.0.0.1:8090", "max_entregas": 5, "visibilidade_segundos": 30 },
  "origem": { "topico": "analises.decididas" },
  "destinos": [
    {
      "nome": "contabil",
      "topico": "contabil.lancamentos",
      "tipo": "exemplo.contabil.lancamento.solicitado.v1",
      "quando": { "caminho": "$.decisao", "igual": "aceito" },
      "sem_assinante": "recusar",
      "mapa": {
        "referencia": "$.identificador",
        "valor_centavos": "$.valor_centavos",
        "natureza": { "$constante": "analise-aceita" }
      }
    },
    {
      "nome": "analitico",
      "topico": "analitico.saida",
      "tipo": "exemplo.analise.registrada.v1",
      "mapa": {
        "identificador": "$.identificador",
        "decisao": "$.decisao",
        "motivo": { "$caminho": "$.motivo", "$padrao": null },
        "canal_origem": "$.canal_origem",
        "decidido_em": "@.time"
      }
    }
  ],
  "leitura": { "max": 10, "espera_segundos": 5 },
  "pausa": { "inicial_segundos": 2, "maxima_segundos": 60 }
}
```

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `DISTRIBUIDOR_CONFIG` | não tem | caminho do arquivo |
| `DISTRIBUIDOR_PORTA` | 8130 | porta de `/saude` |
| `DISTRIBUIDOR_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_URL` | o do arquivo, ou `http://127.0.0.1:8090` | sobrepõe `transporte.url` |

Obrigatórios: `assinatura`, `origem.topico` e ao menos um destino, com `nome`, `topico`, `tipo` e `mapa`. O objeto `transporte` é opcional, e arquivo sem ele é válido. Nomes de destino não se repetem. Um destino não pode ter o mesmo tópico da origem, para não criar laço. `pausa.inicial_segundos` é menor ou igual a `pausa.maxima_segundos`, e os dois são maiores que 0 e vão até 3600, que é o maior atraso que o transporte aceita. A porta de `transporte.url`, se houver, é um número de 1 a 65535, e o endereço não tem espaço.

Padrões: `destinos[].sem_assinante` `recusar`; `leitura.max` 10 e `espera_segundos` 5; `pausa.inicial_segundos` 2 e `maxima_segundos` 60; `transporte.max_entregas` 5 e `visibilidade_segundos` 30. `leitura.espera_segundos` é a espera pedida ao transporte em cada leitura.

O exemplo analítico não leva o contato da pessoa. O que vai para cada destino é escolha de quem escreve o mapa, e o mapa é o lugar de tirar dado pessoal do que não precisa dele.

## Projeto interno

- `configuracao.py`, `mapa.py`, `projecao.py` (monta o evento de cada destino, com a função `identificador`; função pura, com relógio e sorteio recebidos por parâmetro), `transporte.py`, `ciclo.py`, `saude.py`, `__main__.py`.
- Uma linha de execução para o laço e outra para o `/saude`.
- Tamanho: 537 linhas não vazias. A meta inicial era 300. A diferença fica porque vem de comportamento que esta ESPEC pede: a validação da configuração, com 124 linhas, o ciclo com pausa, com 115, e o `/saude`, com 78. Cortar para caber na meta tiraria um deles. O interpretador do mapa, em `mapa.py`, tem 42.

## Por que não há Terraform

O bloco precisa de uma assinatura no tópico de origem e de permissão para publicar nos destinos. Os tópicos de destino pertencem à contabilidade e à área analítica. Um módulo aqui criaria ou alteraria recurso de outro dono.

## Como falha

O bloco não está no caminho da decisão: ele reage depois que ela foi publicada. A falha dele atrasa as saídas e não impede o produto de decidir.

| Falha | Efeito | Isolamento | O que o consumidor faz |
| :---- | :---- | :---- | :---- |
| Processo fora do ar | Contábil e analítico param de receber | As decisões ficam no tópico de origem; o produto e a `comunicacao` seguem | Reinicia. O atraso se resolve sozinho |
| Um destino não aceita publicação | Os destinos anteriores na ordem recebem o evento, e o evento é repetido neles a cada tentativa, com o mesmo `id`; os seguintes não recebem até a falha passar | Rejeição com atraso e pausa. Depois do limite de entregas, o evento vai para as mortas | Corrige o destino e reenvia as mortas. Se um destino pode ficar fora por muito tempo, roda um processo do bloco por destino |
| Um destino sem assinante | Com `recusar`, igual à linha acima | Pausa, com a mensagem servindo de sonda | Sobe quem lê o destino antes, ou usa `seguir` naquele destino |
| Evento sem campo que o mapa exige | Aquele evento não vai a nenhum destino | Rejeição definitiva, com o motivo. Os outros eventos seguem | Corrige o produto ou o mapa e reenvia as mortas |
| Queda entre publicar e confirmar | O evento é publicado de novo em todos os destinos | O `id` é o mesmo nas duas publicações | Quem consome o destino descarta `id` repetido |
| Mapa errado, mas que converte | O destino recebe dado errado em todos os eventos | Nenhum automático | Testa o mapa com os eventos de exemplo antes de trocar a configuração |
| Transporte fora do ar | Nada é lido nem publicado | `degradado`, com nova tentativa no intervalo da pausa. Leitura que falha não gasta entrega | Nada |

O acoplamento entre destinos é o preço de usar um processo só: enquanto o contábil estiver fora, o analítico também não recebe. A saída é configuração, e não código: um processo por destino, cada um com a própria assinatura. Quem configura escolhe entre operar um processo ou isolar os destinos.

## Critérios de aceite

Valem também os critérios comuns `C1` a `C6` de `docs/ARQUITETURA.md`, seção 7.10.

1. Ao iniciar, o bloco cria a assinatura no tópico de origem, e só então `/saude` responde `pronto` verdadeiro.
2. Com dois destinos sem condição, um evento de entrada gera um evento em cada tópico de destino, com o `tipo` de cada um.
3. Destino com `quando` só recebe o evento que satisfaz a igualdade; caminho ausente conta como falso; texto e número de mesmo aspecto não são iguais.
4. Evento que não satisfaz a condição de nenhum destino é confirmado, sem publicação, e conta em `sem_destino`.
5. O evento publicado traz os atributos da tabela, não traz `recebidoem` nem `entregas`, e `data` é o resultado do mapa.
6. O `id` gerado bate com o valor de conferência de papel `projecao` de `docs/ARQUITETURA.md`, seção 7.3. O mesmo evento de origem, tratado duas vezes, gera o mesmo `id` em cada destino, e o `id` difere entre destinos.
7. `correlacao` e `subject` da origem são copiados; o rastro mantém o identificador e muda o trecho. Origem sem `correlacao` recebe a de papel `correlacao`; origem sem `traceparent` válido recebe rastro novo. `duplicidadeverificada` da origem é copiada.
8. Caminho com `@` lê atributo do envelope de origem.
9. As quatro formas do mapa funcionam: caminho obrigatório, `$caminho` com `$padrao`, `$constante`, inclusive com texto de cara de caminho, e objeto aninhado.
10. Campo obrigatório ausente no mapa de um destino aplicável: nenhum destino recebe o evento, e a mensagem é rejeitada em definitivo, com motivo que cita o destino e o caminho, e não o valor.
11. Falha ao publicar no segundo destino: a mensagem não é confirmada, é rejeitada com atraso igual ao intervalo de pausa, e o bloco entra em pausa.
12. A mensagem só é confirmada depois que todas as publicações responderam com sucesso.
13. Publicação respondida com `assinaturas` igual a zero: com `recusar`, a mensagem não é confirmada e é rejeitada com atraso; com `seguir`, é confirmada. Nos dois casos `sem_assinante` sobe. Resposta sem o campo conta como publicada.
14. Em pausa, as mensagens restantes do lote são rejeitadas com o mesmo atraso e o bloco não lê até o fim do intervalo, que dobra a cada falha seguida, até o máximo. As leituras seguintes pedem uma mensagem por vez. Uma mensagem confirmada devolve o intervalo ao inicial, a leitura a `leitura.max` e `/saude` a `ok`. Leitura vazia e rejeição definitiva também devolvem `/saude` a `ok`, sem mudar o intervalo nem o tamanho da leitura. Com uma mensagem que sempre falha e duas boas no mesmo lote, `max_entregas` de 2 ou mais e nenhum reinício do bloco, só a primeira vai para as mortas. Os dois primeiros limites da seção "Pausa" também têm teste; o do reinício não tem: com `max_entregas` igual a 1, as três vão; com várias ruins intercaladas, boas podem ir.
15. Com o transporte recusando conexão, nenhuma entrega é consumida, e o bloco volta a ler quando ele retorna.
16. Configuração sem destino, com nome de destino repetido, com destino sem `mapa`, com destino no tópico de origem, com forma de mapa desconhecida, com campo desconhecido, com pausa acima de 3600 segundos ou com porta inválida ou espaço em `transporte.url` encerra com código 2 e cita o campo. Arquivo sem `transporte` é aceito.
17. `/saude` traz `estado`, `versao`, `pronto`, a dependência do transporte e os contadores `lidos`, `confirmados`, `publicados`, `sem_destino`, `rejeitados`, `definitivos` e `sem_assinante`. A dependência fica `indisponivel` na falha do transporte que causa a pausa e volta a `ok` na leitura seguinte que dá certo, com ou sem mensagem.
18. Nenhuma linha de log contém valor de `data`.
19. Com o transporte fora do ar ao iniciar, o processo não encerra: fica `degradado`, com `pronto` falso, e fica pronto quando o transporte volta.
