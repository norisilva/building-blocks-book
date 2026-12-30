# Contrato do transporte

Este é o contrato entre os blocos que trocam eventos e o que carrega esses eventos. Nesta máquina, quem o cumpre é a ferramenta `ferramentas/transporte-local`. A ferramenta `ferramentas/ponte-de-transporte` cumpre o mesmo contrato sobre tópico e filas de um emulador local, com as diferenças listadas no README dela. Um teste compara as respostas das duas. Ela não foi testada contra o provedor real.

A descrição formal está em `ferramentas/transporte-local/contrato/openapi.json`. Em caso de divergência, vale o arquivo OpenAPI.

## 1. Modelo

- **Tópico:** um nome. Nasce na primeira publicação ou na primeira assinatura. O nome segue `^[a-z0-9][a-z0-9.-]{0,62}$`.
- **Mensagem:** um evento CloudEvents 1.0 em JSON, de até 256 KiB. Isso vale também para os tópicos de entrada de um produto: quem publica já usa o envelope, e só o formato de `data` muda de uma origem para outra.
- **Assinatura:** um leitor com nome, dentro de um tópico. Cada assinatura recebe uma cópia de toda mensagem publicada depois que ela foi criada. Dois processos que leem pela mesma assinatura dividem as mensagens entre si.
- **Recibo:** o identificador de uma entrega. Muda a cada entrega da mesma mensagem e só vale enquanto dura o prazo de visibilidade.

Garantias:

- Entrega de ao menos uma vez. A mesma mensagem pode chegar mais de uma vez.
- Ordem aproximada, da mais antiga para a mais nova, sem garantia. Reentrega e leitores concorrentes quebram a ordem.
- Mensagem publicada em tópico sem assinatura fica guardada, mas nenhuma assinatura criada depois a recebe. A seção 3 diz o que quem publica e quem assina fazem por causa disso.

Toda duração do contrato é um número em segundos e aceita fração.

O contrato não oferece transação entre ler e publicar, ordenação por chave nem filtro no servidor.

## 2. Operações

Todas as rotas ficam sob a URL base do transporte, que por padrão é `http://127.0.0.1:8090`.

### 2.1 Publicar

```
POST /v1/topicos/{topico}/mensagens
Content-Type: application/cloudevents+json
```

O corpo é o evento. Resposta `202`:

```json
{ "topico": "analises.decididas", "posicao": 17, "assinaturas": 2 }
```

- `posicao` é o número de ordem da mensagem no tópico.
- `assinaturas` diz quantas assinaturas receberam a cópia. Zero quer dizer que ninguém vai receber aquela mensagem (seção 3). O campo é opcional no contrato: um adaptador de broker que não sabe a contagem o omite, e quem publica trata a ausência como contagem desconhecida e segue.
- `400` se o corpo não é JSON, chega incompleto, passa de 100 níveis de aninhamento, não traz `specversion`, `id`, `source` e `type`, ou traz atributo opcional fora do tipo descrito no OpenAPI. `413` se passa de 256 KiB.
- Publicar duas vezes o mesmo evento gera duas mensagens. O transporte não remove duplicata.

### 2.2 Assinar

```
PUT /v1/topicos/{topico}/assinaturas/{assinatura}
```

```json
{ "max_entregas": 5, "visibilidade_segundos": 30 }
```

- Cria a assinatura, com `201`, ou confirma que ela já existe, com `200`. A operação é idempotente, e todo bloco a chama ao iniciar.
- Chamar de novo com outros valores atualiza os dois parâmetros e não mexe nas mensagens pendentes.
- Padrões: `max_entregas` 5, inteiro entre 1 e 100; `visibilidade_segundos` 30, número entre 0,1 e 3600.
- A resposta devolve os dois valores em vigor.

### 2.3 Ler

```
POST /v1/topicos/{topico}/assinaturas/{assinatura}/leituras
```

```json
{ "max": 10, "espera_segundos": 5 }
```

Resposta `200`:

```json
{
  "mensagens": [
    { "recibo": "r-9f2c", "entregas": 1, "evento": { "specversion": "1.0", "id": "a-778" } }
  ]
}
```

- Devolve até `max` mensagens disponíveis. Se não há nenhuma, espera até `espera_segundos` e devolve lista vazia.
- Cada mensagem devolvida fica invisível para outras leituras da mesma assinatura por `visibilidade_segundos`.
- `entregas` conta quantas vezes aquela mensagem já foi entregue por esta assinatura, incluindo esta.
- Padrões: `max` 10, inteiro entre 1 e 100; `espera_segundos` 0, número entre 0 e 20.
- Uma leitura que falha por erro do transporte, ou por queda de conexão que ele percebe, não consome entrega. Se a resposta já saiu para a rede e se perdeu, o transporte não percebe: a mensagem volta depois do prazo, com uma entrega a mais.
- `404` se a assinatura não existe.

### 2.4 Confirmar

```
POST /v1/topicos/{topico}/assinaturas/{assinatura}/confirmacoes
```

```json
{ "recibos": ["r-9f2c"] }
```

Resposta `200`:

```json
{ "confirmados": ["r-9f2c"], "desconhecidos": [] }
```

- A mensagem confirmada sai da assinatura para sempre.
- Recibo vencido ou inexistente volta em `desconhecidos`. Isso quer dizer que o prazo de visibilidade acabou e a mensagem pode ter sido entregue de novo. Quem lê trata esse caso como aviso, e não como erro.

### 2.5 Rejeitar

```
POST /v1/topicos/{topico}/assinaturas/{assinatura}/rejeicoes
```

```json
{ "recibos": ["r-9f2c"], "atraso_segundos": 10, "definitivo": false, "motivo": "destino indisponível" }
```

Resposta `200`, no mesmo formato da confirmação, com `rejeitados` no lugar de `confirmados`.

- Com `definitivo` falso, a mensagem volta a ficar disponível depois de `atraso_segundos`, um número entre 0 e 3600, com padrão 0.
- Com `definitivo` verdadeiro, a mensagem vai direto para as mensagens mortas, sem esperar o limite de entregas. Serve para a mensagem que nunca vai passar.
- `motivo` é texto livre de até 200 caracteres. Não deve conter dado do evento. É guardado só na rejeição definitiva, junto da mensagem morta. Na rejeição com atraso ele é aceito e descartado: o registro da falha temporária é o log de quem rejeitou.

## 3. Prontidão e publicação sem assinante

O contrato não guarda mensagem para assinatura futura. Se quem publica começa antes de quem lê ter criado a assinatura, a mensagem se perde sem erro. Três regras fecham essa janela.

1. **Quem lê cria a assinatura antes de se declarar pronto.** O bloco chama `PUT` da assinatura ao iniciar, e o `/saude` dele só responde `pronto` verdadeiro depois que todas as assinaturas foram criadas (`docs/ARQUITETURA.md`, seção 7.5).
2. **Quem sobe o conjunto respeita a ordem.** Para cada tópico, quem lê fica pronto antes de quem publica ser iniciado. Em ambiente com infraestrutura declarada, a assinatura é criada antes de qualquer processo, e é isso que o módulo Terraform da `ingestao` faz para os tópicos de entrada.
3. **Quem publica não confia na ordem.** Se a resposta da publicação traz `assinaturas` igual a zero, o bloco trata o caso conforme o campo `sem_assinante` da própria configuração:

| `sem_assinante` | O que o bloco faz |
| :---- | :---- |
| `recusar`, o padrão | Trata como falha temporária: não confirma a mensagem de origem, rejeita com atraso e entra em pausa. Escreve um log de `nivel` `aviso` com a mensagem `publicacao sem assinante` e o tópico, e soma no contador `sem_assinante`. |
| `seguir` | Considera publicado, escreve o mesmo log e soma no mesmo contador. Serve para tópico que, por decisão de quem configura, pode não ter leitor. |

A regra 3 só protege o primeiro leitor. Com uma assinatura criada, a contagem deixa de ser zero, e o leitor que assina depois perde o que saiu antes. Com mais de um leitor, a proteção é a regra 2.

A cópia publicada sem assinante fica guardada no tópico e nunca é entregue. Quando o assinante aparece, a nova tentativa publica outra cópia, com o mesmo `id`, e só essa chega. Com `recusar`, a mensagem de origem gasta uma entrega a cada tentativa; se o assinante não aparecer até o limite, ela vai para as mensagens mortas de quem lê, de onde pode ser reenviada.

## 4. Reentrega

Uma mensagem lida e não confirmada volta a ficar disponível quando vence o prazo de visibilidade ou quando é rejeitada sem `definitivo`. A cada nova entrega, `entregas` sobe um.

Quando uma mensagem já foi entregue `max_entregas` vezes e volta sem confirmação, ela não é entregue de novo: vai para as mensagens mortas, com o motivo `limite de entregas`.

Consequências para quem lê:

- O processamento precisa terminar dentro do prazo de visibilidade. Se não termina, outro leitor recebe a mesma mensagem enquanto o primeiro ainda trabalha.
- Cada leitura bem-sucedida conta como uma entrega, mesmo quando a falha é de uma dependência e não da mensagem. Quem lê para de ler enquanto a dependência está fora, para não gastar as entregas de mensagens boas. A regra comum da pausa está em `docs/ARQUITETURA.md`, seção 7.4.
- O contrato não oferece estender o prazo de uma mensagem já lida.

## 5. Mensagens mortas

Cada assinatura tem a própria lista de mensagens mortas.

```
GET  /v1/topicos/{topico}/assinaturas/{assinatura}/mortas?max=50
POST /v1/topicos/{topico}/assinaturas/{assinatura}/mortas/{posicao}/reenvio
```

A listagem responde `200`:

```json
{
  "mortas": [
    { "posicao": 17, "entregas": 5, "motivo": "limite de entregas", "morta_em": "2030-01-15T12:03:00Z", "evento": { "specversion": "1.0", "id": "a-778" } }
  ]
}
```

- O reenvio devolve a mensagem para a assinatura, com `entregas` em zero, e responde `204`. `404` se a posição não está entre as mortas.
- Mensagem morta não expira nem é apagada pelo transporte.
- Ninguém lê as mensagens mortas por conta própria. Olhar a lista e decidir o reenvio é trabalho de quem opera o bloco, e o `/saude` do transporte mostra quantas existem por assinatura.

## 6. Diagnóstico

```
GET /saude
GET /v1/topicos
```

`/saude` segue `docs/ARQUITETURA.md`, seção 7.5, e traz o total de mortas e a contagem por assinatura:

```json
{
  "bloco": "transporte-local",
  "versao": "1.0.0",
  "estado": "ok",
  "pronto": true,
  "contadores": { "publicadas": 120, "mortas": 3 },
  "assinaturas": [
    { "topico": "analises.decididas", "assinatura": "distribuidor-exemplo", "pendentes": 0, "em_processamento": 1, "mortas": 3 }
  ]
}
```

`contadores.mortas` é a soma de `assinaturas[].mortas`, lida do armazenamento, e não zera no reinício. `contadores.publicadas` vive em memória.

No `transporte-local`, `/saude` responde 503 quando o arquivo está travado, mesmo que a trava só impeça a escrita. A mensagem que esgotou o limite de entregas só passa a contar em `mortas` na leitura seguinte; até lá, conta em `pendentes`.

`/v1/topicos` devolve, por tópico, o total de mensagens e, por assinatura, as mesmas três contagens. Serve para pessoa e para teste. Os blocos não dependem de `/v1/topicos` nem de `/saude` do transporte: a sonda deles é a própria leitura.

## 7. Erros

Erro responde com `application/problem+json`, com `type` no formato `urn:ferramenta:transporte-local:erro:<codigo>`.

| Situação | Status | Código |
| :---- | :---- | :---- |
| Corpo que não é JSON, incompleto ou com mais de 100 níveis de aninhamento | 400 | `corpo-malformado` |
| Evento sem atributo obrigatório ou com atributo opcional de tipo inválido | 400 | `evento-invalido` |
| Nome de tópico ou assinatura fora do padrão | 400 | `nome-invalido` |
| Parâmetro fora do intervalo | 422 | `parametro-invalido` |
| Tópico, assinatura ou posição inexistente | 404 | `nao-encontrado` |
| Corpo acima de 256 KiB | 413 | `corpo-grande` |
| Método que a rota não aceita | 405 | `metodo-nao-permitido` |
| Pedido HTTP recusado antes das rotas | o status do erro HTTP, como 414 ou 501 | `pedido-invalido` |
| Falha de armazenamento ou erro inesperado | 500 | `falha-interna` |

## 8. O que cada bloco usa

| Bloco | Publicar | Assinar | Ler | Confirmar | Rejeitar |
| :---- | :---- | :---- | :---- | :---- | :---- |
| `ingestao` | sim | sim | sim | sim | sim |
| `distribuidor` | sim | sim | sim | sim | sim |
| `comunicacao` | sim | sim | sim | sim | sim |
| produto do desafio | não | não | não | não | não |

O produto não fala com o transporte. Quem fala por ele é a `ingestao`. Os scripts de `executar/` e a prova de `desafio/aceite/` falam com o transporte por HTTP, no papel dos sistemas de origem e dos sistemas que leem as saídas.

Cada bloco traz o próprio cliente deste contrato, um módulo `transporte.py` de poucas dezenas de linhas sobre `urllib`. O código se repete nos três blocos de propósito: um cliente comum seria biblioteca compartilhada.

## 9. O que um adaptador de broker real teria de cumprir

A `ponte-de-transporte` testa este encaixe contra um emulador de SNS e SQS. Para os demais brokers, a seção é de projeto.

| Operação do contrato | O que o broker precisa oferecer |
| :---- | :---- |
| Publicar | publicação em tópico com distribuição para várias assinaturas; a contagem de assinaturas é opcional |
| Assinar | criação idempotente de fila ou grupo de consumo ligado ao tópico |
| Ler | leitura em lote com espera e prazo de visibilidade, ou equivalente |
| Confirmar | confirmação por mensagem |
| Rejeitar com atraso | devolução com atraso por mensagem |
| Rejeitar em definitivo | publicação na fila de mensagens mortas seguida de confirmação |
| Limite de entregas | contagem de entregas e desvio automático para mensagens mortas |

Onde o encaixe é imperfeito:

- Brokers baseados em registro com posição por partição não têm confirmação por mensagem nem prazo de visibilidade. Neles, o adaptador teria de emular as duas coisas, e a emulação muda a garantia de ordem.
- A listagem e o reenvio de mensagens mortas podem virar operação administrativa do broker, fora do adaptador. A `ponte-de-transporte` oferece as duas operações. Nela, as mortas expiram em 14 dias, o evento vai até 255 KiB, os recibos não sobrevivem ao reinício e a leitura interrompida conta como entrega. Levar as esgotadas para as mortas consome o prazo das outras do lote, com as condições descritas no README dela.
- O limite de 256 KiB é o do transporte local. Cada broker tem o seu.
- Serviços de fila gerenciada costumam aceitar prazo de visibilidade e atraso só em segundos inteiros. O adaptador arredonda as frações para cima, como faz a `ponte-de-transporte`.
- Um broker que não informa quantas assinaturas receberam a publicação deixa a regra 3 da seção 3 sem efeito. Nele, a proteção é a regra 2: a assinatura criada pela infraestrutura, antes dos processos.
