# ESPEC: ingestao

Forma: componente acoplado em tempo de execução. Roda ao lado do produto, um por produto. Porta padrão 8110, só para saúde. Com Terraform.

Leia antes: `docs/ARQUITETURA.md`, seções 7.2 a 7.10, e `docs/CONTRATO-DO-TRANSPORTE.md`. O que está lá vale aqui e não é repetido. Os eventos usados nos exemplos estão em `docs/EVENTOS-DO-DESAFIO.md`.

## O que faz

Entrega ao produto, por HTTP, um evento canônico e rastreável para cada mensagem que chega em N tópicos, e publica a resposta do produto em um tópico de saída. O produto não conhece o transporte, o formato de cada origem nem a reentrega.

Para cada mensagem lida, nesta ordem:

1. converte `data`, do formato da origem para o do domínio, por um mapa declarativo;
2. carimba o envelope com as informações de controle e rastro;
3. se configurada, reserva a chave na `idempotencia`;
4. entrega o evento ao produto e espera a resposta;
5. publica a resposta no tópico de saída;
6. conclui a chave e confirma a mensagem.

## O que não faz

- Não decide nada de negócio e não interpreta a resposta do produto.
- Não valida regra de domínio. Confere só que os campos pedidos pelo mapa existem.
- Não transforma valor: não converte tipo, não soma, não formata. O mapa só move e fixa valores.
- Não converte envelope: a mensagem de origem já é CloudEvents. O que o mapa resolve é o formato de `data`.
- Não garante ordem nem entrega única.
- Não atende mais de um produto por processo.

## Descritor

`bloco.json` segue `docs/ARQUITETURA.md`, seção 7.2. `forma` é `componente-acoplado-em-tempo-de-execucao`, `usa` é `["idempotencia"]`, e `contratos`, `proposito` e o mínimo de `palavras_chave` são os da tabela daquela seção.

## Contrato

- `contrato/configuracao.schema.json`: o arquivo de configuração.
- `contrato/asyncapi.json`: o que o bloco lê e o que publica (AsyncAPI 3.0).
- `contrato/destino.openapi.json`: as duas rotas que o produto precisa oferecer, e o `/saude` do bloco (OpenAPI 3.1).

### O mapa

Cada entrada tem um mapa que diz como montar o `data` canônico. Cada chave do mapa é um campo de destino, e o valor é uma destas quatro formas:

| Forma | Sentido |
| :---- | :---- |
| `"$.pedido.id"` | caminho obrigatório; se a chave não existe na origem, a conversão falha |
| `{"$caminho": "$.cliente.email", "$padrao": null}` | caminho opcional; se a chave não existe, vale o padrão |
| `{"$constante": "canal-a"}` | valor fixo, de qualquer tipo JSON |
| `{"email": ..., "telefone": ...}` | objeto aninhado, cujos campos seguem as mesmas quatro formas |

- A notação de caminho é a de `docs/ARQUITETURA.md`, seção 7.3: `$.a.b` lê do `data` de origem, e `@.a`, do envelope de origem.
- As chaves que começam com `$` são reservadas à notação. Nome de campo de destino segue `^[A-Za-z0-9_-]+$`, e por isso um objeto é sempre ou uma forma, ou um objeto aninhado, sem ambiguidade.
- Texto solto como valor é sempre caminho. Para fixar um texto, usa-se `$constante`, inclusive quando o texto parece um caminho.
- Chave presente com valor nulo conta como presente: o nulo é copiado, e o padrão não é usado.
- Se o `data` de origem não é um objeto, todo caminho com `$` falha.

O interpretador do mapa está repetido no `distribuidor`, sem código em comum.

### O carimbo

O evento canônico é um CloudEvents novo, derivado da mensagem de origem pela tabela de `docs/ARQUITETURA.md`, seção 7.3. O que é próprio deste bloco:

| Atributo | Valor |
| :---- | :---- |
| `id` | `identificador("canonico", <source da origem>, <id da origem>, <assinatura>, <tópico de entrada>)` |
| `source` | `urn:bloco:ingestao:<assinatura>` |
| `type` | o `tipo` configurado na entrada |
| `time` | o instante da conversão |
| `subject` | o valor do caminho configurado em `assunto`, se houver e se for texto ou número; senão, o `subject` da origem, se for texto não vazio |
| `correlacao` | a da origem, se for texto não vazio; senão, `identificador("correlacao", <source da origem>, <id da origem>)` |
| `traceparent` | o da origem, com novo trecho, se veio e é válido; senão, um rastro novo |
| `origemtopico`, `origemid` | o tópico de entrada e o `id` da mensagem de origem |
| `recebidoem` | o instante em que esta entrega foi lida do transporte |
| `entregas` | o número desta entrega, como o transporte informou |
| `duplicidadeverificada` | `false`, só quando a `idempotencia` estava indisponível e o bloco seguiu; nos outros casos, ausente |
| `data` | o resultado do mapa |

A reentrega da mesma mensagem gera o mesmo `id` e a mesma `correlacao`. `recebidoem`, `entregas`, `time` e o trecho do rastro mudam a cada entrega. `duplicidadeverificada` da origem não é copiada para o canônico: ela fala da verificação de outro bloco.

### A conversa com o produto

O bloco faz `POST` na URL configurada em `destino.url`, com `Content-Type: application/cloudevents+json` e o evento canônico no corpo.

| Resposta do produto | O que o bloco faz |
| :---- | :---- |
| `200` com um objeto JSON | publica um evento no tópico de saída, com esse objeto em `data`, conclui a chave e confirma |
| `204` | não publica nada, conclui a chave e confirma |
| `422` | libera a chave e rejeita em definitivo, com o motivo `recusada pelo destino` |
| `5xx`, outro status, corpo de `200` que não é objeto JSON válido, falha de conexão ou fim do prazo | falha temporária do destino: libera a chave, rejeita com atraso e entra em pausa |

O prazo é contado do início da conexão e corta a leitura da resposta: resposta que chega em gotas não o estica. Na conexão, no aperto de mão TLS e no envio, ele vale por operação de rede, sem descontar o que já passou; se essas etapas demoram, a troca passa do prazo. Corpo com `NaN`, número infinito ou texto que não cabe em UTF-8 não é JSON válido, porque não poderia ser republicado.

O evento de saída é derivado do canônico pela tabela comum: `id` igual a `identificador("saida", <source do canônico>, <id do canônico>)`, `type` igual a `saida.tipo`, `subject`, `correlacao` e `duplicidadeverificada` copiados, rastro com novo trecho, e `origemtopico` e `origemid` iguais aos do canônico. Não leva `recebidoem` nem `entregas`.

O produto também oferece uma rota de saúde, em `destino.saude_url`, que responde 200 quando ele pode receber eventos. O bloco a usa só como sonda da pausa.

### Publicação da saída

| Resposta do transporte | O que o bloco faz |
| :---- | :---- |
| `202` com `assinaturas` maior que zero, ou sem o campo | segue: conclui a chave e confirma |
| `202` com `assinaturas` igual a zero e `saida.sem_assinante` em `recusar`, o padrão | falha temporária: libera a chave, rejeita com atraso e entra em pausa |
| `202` com `assinaturas` igual a zero e `saida.sem_assinante` em `seguir` | segue, com log de aviso e contador |
| erro, falha de conexão ou fim do prazo | falha temporária do transporte: libera a chave, rejeita com atraso e entra em pausa |

### Pausa

A pausa é a de `docs/ARQUITETURA.md`, seção 7.4. Depois de uma falha temporária, o bloco lê o tópico em que ela ocorreu com `max` igual a 1, até uma mensagem desse tópico ser confirmada. Confirmação em outro tópico não muda isso, e rejeição definitiva também não. Assim uma mensagem que sempre falha gasta só as próprias entregas, e as que estavam no lote com ela perdem uma. O limite: com várias ruins no mesmo tópico, cada confirmação volta ao lote inteiro, a ruim seguinte falha, e uma boa pode chegar ao limite de entregas sem passar pelo produto. Outro limite: a marca da leitura unitária vive só em memória, e o reinício do bloco devolve a leitura a `leitura.max`. Mesmo com uma só ruim, as boas que vêm depois dela no lote vão para as mortas, sem passar pelo produto, quando há um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: um com `max_entregas` 2, quatro seguidos com 5. Queda durante o tratamento da ruim também conta. O código fica assim nesta versão, porque guardar a marca pediria estado em disco no bloco. Com `leitura.max` igual a 1, nenhum dos dois ocorre. Um terceiro não precisa de mensagem ruim: com o produto ou a `idempotencia` fora, os mesmos reinícios levam o lote inteiro para as mortas, se a dependência ainda está fora na leitura seguinte ao último. Nele, `leitura.max` igual a 1 só reduz a perda: a primeira da fila ainda pode chegar ao limite. As dependências deste bloco e a sonda de cada uma:

| Dependência | Sonda |
| :---- | :---- |
| produto | `GET destino.saude_url`, status 200 |
| `idempotencia` | `GET <idempotencia.url>/saude`, status 200 |
| transporte | a própria leitura |
| saída sem assinante | nenhuma; a mensagem serve de sonda |
| pedido recusado pela `idempotencia` | nenhuma; ela está de pé, e a mensagem serve de sonda |

Exceção que o código não previu, ao tratar uma mensagem, segue o caminho da falha temporária: libera a chave, rejeita com atraso e pausa, sem marcar dependência e com log de `nivel` `erro`. Fora do tratamento, inclusive ao criar as assinaturas, ela vira log de erro, e o bloco tenta de novo depois do intervalo.

O bloco tem uma linha de execução só para o ciclo, mais a do `/saude`. A cada volta, lê cada entrada, uma depois da outra, sem espera. Se a volta inteira veio vazia, dorme `leitura.espera_segundos` antes da próxima. A pausa vale para todas as entradas, porque as dependências são as mesmas.

O lote é tratado em série. Antes de cada mensagem depois da primeira, o bloco confere se o tempo já gasto desde a leitura, somado a `destino.tempo_limite_segundos`, ainda cabe em `transporte.visibilidade_segundos`. Se não cabe, devolve o resto do lote com atraso zero e sem pausa. As devolvidas perdem uma entrega.

Leitura respondida com `404` quer dizer que o transporte perdeu a assinatura. O bloco a cria de novo e repete a leitura, sem pausa.

### Idempotência

Opcional. Se `idempotencia.url` está na configuração, antes de entregar ao produto o bloco reserva a chave `<assinatura>:<id do evento canônico>`, com `reserva_segundos` e `validade_segundos` da configuração. A reserva devolve um `dono`, que o bloco usa para concluir ou liberar.

O que acontece com a chave em cada caminho:

| Situação | Chave | Mensagem |
| :---- | :---- | :---- |
| reserva responde chave nova (`201`) | fica reservada por este processo | segue para o produto |
| reserva responde chave concluída (`200`) | não muda | confirmada, sem chamar o produto; conta em `duplicados` |
| reserva responde em andamento (`409`) | não muda | rejeitada com atraso igual ao `Retry-After`, limitado entre 1 e 3600 segundos; não entra em pausa, porque não é falha de dependência |
| produto responde `200` e a saída é publicada | concluída | confirmada |
| produto responde `204` | concluída | confirmada |
| produto responde `422` | liberada | rejeitada em definitivo. A chave fica livre para que o reenvio da morta, depois da correção, chegue ao produto |
| falha temporária do produto | liberada | rejeitada com atraso; pausa |
| falha ao publicar a saída, inclusive sem assinante | liberada | rejeitada com atraso; pausa |
| a liberação falha | fica reservada até `reserva_segundos` vencer; a reentrega que chegar antes recebe `409` | a mensagem segue o caminho que já ia seguir; log de aviso |
| a conclusão falha depois de publicar | fica reservada até vencer e depois volta a ser nova | confirmada mesmo assim: o efeito já foi publicado. Log de aviso |
| `idempotencia` indisponível na reserva, com `se_indisponivel` em `recusar`, o padrão | não muda | rejeitada com atraso; pausa |
| `idempotencia` indisponível na reserva, com `se_indisponivel` em `seguir` | não muda | segue para o produto, com `duplicidadeverificada` falso; não há conclusão nem liberação |
| `idempotencia` recusa a reserva com outro status, como `400`, `404` ou `422` | não muda | rejeitada com atraso; pausa, qualquer que seja `se_indisponivel`: é erro de configuração, e seguir desligaria a verificação sem ninguém decidir |
| o processo cai depois de reservar | vence sozinha em `reserva_segundos` | volta pelo prazo de visibilidade |

Indisponível quer dizer falha de conexão, fim do prazo de `idempotencia.tempo_limite_segundos` ou status `5xx`.

## Configuração

Arquivo JSON, em `--config` ou `INGESTAO_CONFIG`. Exemplo:

```json
{
  "assinatura": "produto-exemplo",
  "transporte": { "url": "http://127.0.0.1:8090", "max_entregas": 5, "visibilidade_segundos": 30 },
  "entradas": [
    {
      "topico": "pedidos.canal-a",
      "tipo": "exemplo.analise.solicitada.v1",
      "assunto": "$.pedido.id",
      "mapa": {
        "identificador": "$.pedido.id",
        "valor_centavos": "$.pedido.valor",
        "canal_origem": { "$constante": "canal-a" },
        "contato": {
          "email": { "$caminho": "$.cliente.email", "$padrao": null },
          "telefone": { "$caminho": "$.cliente.celular", "$padrao": null }
        }
      }
    }
  ],
  "destino": { "url": "http://127.0.0.1:8200/v1/eventos", "saude_url": "http://127.0.0.1:8200/saude", "tempo_limite_segundos": 5 },
  "saida": { "topico": "analises.decididas", "tipo": "exemplo.analise.decidida.v1", "sem_assinante": "recusar" },
  "idempotencia": { "url": "http://127.0.0.1:8120", "reserva_segundos": 60, "validade_segundos": 86400, "tempo_limite_segundos": 2, "se_indisponivel": "recusar" },
  "leitura": { "max": 10, "espera_segundos": 1 },
  "pausa": { "inicial_segundos": 2, "maxima_segundos": 60 }
}
```

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `INGESTAO_CONFIG` | não tem | caminho do arquivo |
| `INGESTAO_PORTA` | 8110 | porta de `/saude` |
| `INGESTAO_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_URL` | o do arquivo, ou `http://127.0.0.1:8090` | sobrepõe `transporte.url` |

Obrigatórios: `assinatura`, ao menos uma entrada, com `topico`, `tipo` e `mapa`, `destino.url` e `saida`, com `topico` e `tipo`. O objeto `transporte` é opcional, e arquivo sem ele é válido.

Padrões: `destino.saude_url` é `/saude` no mesmo endereço de `destino.url`; `destino.tempo_limite_segundos` 5; `saida.sem_assinante` `recusar`; `idempotencia.reserva_segundos` 60, `validade_segundos` 86400, `tempo_limite_segundos` 2, `se_indisponivel` `recusar`; `leitura.max` 10 e `espera_segundos` 1; `pausa.inicial_segundos` 2 e `maxima_segundos` 60; `transporte.max_entregas` 5 e `visibilidade_segundos` 30.

Regras entre campos, todas conferidas ao iniciar:

- `destino.tempo_limite_segundos` é menor que `transporte.visibilidade_segundos`. O produto não pode demorar mais que o prazo em que a mensagem fica invisível.
- Com `idempotencia`, `reserva_segundos` é maior ou igual a `transporte.visibilidade_segundos`. A reserva não pode vencer com o produto ainda trabalhando.
- `pausa.inicial_segundos` é menor ou igual a `pausa.maxima_segundos`.
- Dois itens de `entradas` não repetem o mesmo `topico`, e nenhuma entrada usa o tópico de `saida`.

## Projeto interno

- `configuracao.py`: carrega e valida.
- `mapa.py`: aplica o mapa. Função pura.
- `carimbo.py`: monta o evento canônico e o de saída, com a função `identificador`. Função pura, com relógio e sorteio recebidos por parâmetro.
- `transporte.py`, `destino.py`, `chaves.py`: os três clientes HTTP, cada um com uma responsabilidade.
- `ciclo.py`: ler, tratar e confirmar, e a pausa.
- `saude.py` e `__main__.py`.
- Uma linha de execução para o ciclo e outra para o `/saude`.
- Tamanho: 811 linhas não vazias. A meta inicial era 400. A diferença fica porque vem da validação da configuração, que cita o campo errado, e do ciclo, que trata cada falha de um jeito. O README detalha.

## Terraform

`terraform/` provisiona, em um provedor de nuvem pública, o que o bloco precisa quando os tópicos são de um broker gerenciado.

- Entradas: a lista de tópicos de origem já existentes, o nome da assinatura, `max_entregas`, `visibilidade_segundos` em segundos inteiros e a retenção das mensagens mortas.
- Recursos, por tópico: uma fila de assinatura, uma fila de mensagens mortas, a política de desvio depois de `max_entregas`, a ligação entre o tópico e a fila e a permissão de entrega. Mais uma política de leitura e confirmação para a identidade do bloco.
- Saídas: o endereço de cada fila e de cada fila de mortas, e o identificador da política.
- `terraform/EXCECAO.md` registra o provedor, o motivo e o custo de saída, como em `docs/ARQUITETURA.md`, seção 5.
- `terraform/exemplo/` é uma configuração raiz mínima: cria dois tópicos de exemplo, chama o módulo e mostra as saídas. É ela que se aplica no emulador.

Nenhuma linha deste bloco usa o que o módulo cria. Falta o adaptador que troca o cliente do transporte local pelo do broker, e ele não foi escrito (`docs/ARQUITETURA.md`, seção 4). O módulo mostra o que o bloco precisa fora do modo local e não o torna pronto para a nuvem. O README abre a seção de Terraform com essa frase.

O Terraform e o emulador existem nesta máquina, fora do PATH. Os caminhos e os comandos estão em `docs/AMBIENTE-DE-CONSTRUCAO.md`. Cada fila leva cerca de 25 segundos para ser criada no emulador.

## Como falha

A `ingestao` roda uma por produto. A falha dela para um produto, e não todos. O risco que ela concentra é outro: todo evento do produto passa por ela, e um mapa errado estraga todos.

| Falha | Efeito | Isolamento | O que o consumidor faz |
| :---- | :---- | :---- | :---- |
| Processo fora do ar | O produto para de receber eventos | As mensagens ficam no transporte e nada se perde. Os outros produtos têm a própria instância | Reinicia o processo. O produto não precisa de nenhum tratamento |
| Produto fora do ar ou lento | Nenhum evento é tratado | Pausa, com sonda na rota de saúde do produto. As mensagens que estavam em mãos perdem uma entrega; as outras, nenhuma. Isso vale enquanto o bloco não reinicia: cada reinício com o produto ainda fora gasta mais uma entrega do lote, que pode ir inteiro para as mortas | Corrige o produto. A leitura volta sozinha. Não reinicia o bloco enquanto o produto está fora; se reiniciou, confere as mortas e as reenvia |
| Produto saudável que sempre falha para um pedido | Aquele pedido é reentregue até o limite e vai para as mortas; durante cada intervalo, os outros esperam | O limite de entregas e a leitura de uma mensagem por vez, naquele tópico, depois da falha: os outros do lote perdem uma entrega por falha em lote. Com várias ruins no tópico, ou com reinícios seguidos do bloco durante a pausa, um bom pode chegar ao limite | Faz o produto responder `422` ao que nunca vai aceitar. Reenvia as mortas depois da correção. Usa `leitura.max` igual a 1 se não pode perder a vez das boas |
| Mensagem que o mapa não converte | Aquela mensagem não chega ao produto | Rejeição definitiva, com o motivo. As outras seguem | O dono da origem corrige o formato, ou o dono do produto corrige o mapa e reenvia as mortas |
| Mapa errado, mas que converte | O produto recebe dado errado em todos os eventos | Nenhum isolamento automático: é o risco de mudança deste bloco | Testa o mapa com os eventos de exemplo antes de trocar a configuração |
| Transporte fora do ar | Nada é lido nem publicado | O bloco fica `degradado` e tenta de novo com o intervalo da pausa. Leitura que falha não gasta entrega | Nada |
| Tópico de saída sem assinante | Com `recusar`, nenhuma resposta é dada como publicada, e o fluxo para | Pausa. A mensagem usada como sonda gasta entregas e pode chegar às mortas | Sobe quem lê a saída antes da `ingestao`. Se a saída pode ficar sem leitor, usa `seguir` |
| `idempotencia` fora do ar | Conforme `se_indisponivel`: o fluxo para, ou segue com risco de duplicidade marcado no evento | A escolha é do consumidor, na configuração. Com `recusar`, a sonda é a rota de saúde da `idempotencia` | Decide qual dos dois preços prefere, antes de ir para produção |
| Queda entre publicar a saída e confirmar | A mensagem é reentregue e o produto é chamado de novo | O evento de saída sai com o mesmo `id` | Quem consome a saída descarta `id` repetido. Com a `idempotencia`, a janela diminui e não some |
| Produto demora mais que a visibilidade | Outro leitor receberia a mesma mensagem | A configuração recusa prazo de destino maior ou igual à visibilidade | Ajusta os dois prazos |

O produto precisa ser idempotente na prática: a mesma entrada, a mesma decisão. Uma função de decisão sem efeito colateral cumpre isso sem esforço.

## Critérios de aceite

Valem também os critérios comuns `C1` a `C6` de `docs/ARQUITETURA.md`, seção 7.10.

Mapa:

1. Caminho obrigatório presente é copiado; ausente gera erro que cita o caminho e não cita o valor.
2. `$caminho` ausente usa o `$padrao`, inclusive quando o padrão é nulo.
3. `$constante` é copiada como está, inclusive quando o valor é um texto com cara de caminho, como `"$.a.b"`.
4. Campo de destino aninhado é montado com as mesmas regras.
5. Caminho com `@` lê atributo do envelope de origem.
6. Valor presente e nulo em caminho obrigatório é aceito e copiado como nulo; em `$caminho`, o nulo é copiado e o padrão não é usado.
7. `data` de origem que não é objeto faz falhar o caminho com `$`.

Carimbo:

8. O evento canônico traz todos os atributos da tabela do carimbo, e `data` é o resultado do mapa.
9. O `id` e a `correlacao` gerados batem com os valores de conferência de `docs/ARQUITETURA.md`, seção 7.3, para as mesmas entradas.
10. A mesma mensagem de origem, convertida duas vezes, gera o mesmo `id` e a mesma `correlacao`.
11. `correlacao` e `traceparent` da origem são preservados; o rastro mantém o identificador e muda o trecho. `traceparent` inválido é trocado por um novo, válido.
12. O evento de saída herda `subject`, `correlacao`, `origemtopico` e `origemid`, tem o `id` de papel `saida`, não traz `recebidoem` nem `entregas`, e `data` é igual ao corpo devolvido pelo produto.

Ciclo:

13. Ao iniciar, o bloco cria a assinatura em cada tópico de entrada, com `max_entregas` e `visibilidade_segundos` da configuração, e só então `/saude` responde `pronto` verdadeiro.
14. Com o transporte fora do ar ao iniciar, o processo não encerra: responde `degradado` com `pronto` falso e fica pronto quando o transporte volta.
15. Com duas entradas de formatos diferentes, o produto recebe eventos com o mesmo formato de `data`.
16. Resposta 200 com objeto: o evento de saída é publicado e só depois a mensagem é confirmada.
17. Resposta 204: nada é publicado e a mensagem é confirmada.
18. Resposta 422: a mensagem é rejeitada em definitivo, com o motivo `recusada pelo destino`.
19. Resposta 500, conexão recusada, fim do prazo ou corpo que não é objeto JSON: a mensagem é rejeitada com atraso igual ao intervalo de pausa, e nada é publicado.
20. Mensagem que o mapa não converte é rejeitada em definitivo, sem chamar o produto, com motivo que cita o caminho e não o valor.
21. Falha ao publicar a saída: a mensagem não é confirmada e é rejeitada com atraso.
22. Publicação respondida com `assinaturas` igual a zero: com `recusar`, a mensagem não é confirmada, é rejeitada com atraso e `sem_assinante` sobe; com `seguir`, a mensagem é confirmada e `sem_assinante` sobe. Resposta sem o campo `assinaturas` é tratada como publicada.

Pausa:

23. Depois de uma falha temporária do destino, as mensagens restantes do lote são rejeitadas com o mesmo atraso, sem chamar o produto, e o bloco não lê enquanto o intervalo não termina.
24. No fim do intervalo, o bloco chama `destino.saude_url`. Com a sonda falhando, não há leitura e o intervalo dobra, até o máximo. Com a sonda passando, a leitura volta.
25. Em pausa, `/saude` responde `degradado`, com a dependência que falhou como `indisponivel`. Depois que a sonda passa, volta a `ok`. O intervalo volta ao inicial depois de uma mensagem confirmada.
26. Com o destino fora do ar por dez intervalos seguidos, nenhuma mensagem além das do primeiro lote tem entrega consumida.

44. Com uma mensagem que sempre falha na frente do lote, `max_entregas` de 2 ou mais e nenhum reinício do bloco, só ela vai para as mortas; as outras chegam ao produto. Depois da primeira confirmação no mesmo tópico, a leitura dele volta a `leitura.max`. Confirmações em outro tópico não a devolvem, e os outros tópicos seguem com `leitura.max`.
45. Exceção inesperada ao tratar uma mensagem segue o caminho da falha temporária, com `evento_id` no log. Exceção inesperada ao assinar vira log JSON, e o bloco insiste.

Idempotência:

27. Sem `idempotencia` na configuração, nenhuma chamada é feita a esse bloco.
28. Chave nova: o produto é chamado e, depois da publicação, a chave é concluída com o `dono` recebido na reserva.
29. Chave concluída: a mensagem é confirmada sem chamar o produto, e `duplicados` sobe.
30. Chave em andamento: a mensagem é rejeitada com atraso igual ao `Retry-After`, sem chamar o produto e sem pausa.
31. Resposta 204 conclui a chave. Resposta 422, falha temporária do produto e falha ao publicar liberam a chave, com o `dono`.
32. Conclusão que falha depois de publicar: a mensagem é confirmada mesmo assim, com log de aviso.
33. `idempotencia` indisponível com `recusar`: rejeição com atraso e pausa, com sonda em `<url>/saude`. Com `seguir`: o produto é chamado, e o evento canônico e o de saída levam `duplicidadeverificada` falso.
46. Reserva respondida com `400`, `404` ou `422` não conta como `idempotencia` indisponível: a mensagem é rejeitada com atraso e há pausa, também com `seguir`.

Configuração e saúde:

34. Configuração sem `assinatura`, sem entrada, sem `destino.url` ou sem `saida` encerra com código 2 e cita o campo. Arquivo sem `transporte` é aceito.
35. `tempo_limite_segundos` maior ou igual a `visibilidade_segundos`, `reserva_segundos` menor que `visibilidade_segundos`, pausa inicial maior que a máxima, tópico de entrada repetido ou igual ao de saída: cada um encerra com código 2 e cita o campo.
36. Forma de mapa desconhecida, como chave `$outra`, objeto vazio ou `$caminho` sem `$padrao`, encerra com código 2. Campo desconhecido na configuração também.
37. `destino.saude_url` ausente vale `/saude` no endereço de `destino.url`.
38. `/saude` traz `estado`, `versao`, `pronto`, as dependências `transporte`, `destino` e, se configurada, `idempotencia`, e os contadores `lidos`, `confirmados`, `entregues`, `publicados`, `rejeitados`, `definitivos`, `sem_assinante` e `duplicados`.
39. Nenhuma linha de log contém valor de `data`.

Terraform:

40. `terraform/EXCECAO.md` existe e traz provedor, motivo e custo de saída, e o `bloco.json` repete os três em `portabilidade.excecao`.
41. O módulo declara as entradas e as saídas listadas nesta ESPEC, e `validate` passa em `terraform/` e em `terraform/exemplo/`.
42. `apply` de `terraform/exemplo/` no emulador termina sem erro; a linha de comando do provedor lista as filas de assinatura e de mortas de cada tópico; uma mensagem publicada no tópico de exemplo é lida na fila de assinatura; `destroy` remove tudo. O README registra os comandos, a data e o resultado de cada passo, e diz que o emulador não cobra permissão.
43. O README diz, na abertura da seção de Terraform, que nenhuma linha do bloco usa o que o módulo cria.

Os critérios 40 a 43 não são testes de `unittest`: são conferência registrada no README. Se o emulador não subir, o README diz "não testado" e traz o erro exato.
