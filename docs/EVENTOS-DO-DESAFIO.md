# Eventos do produto do desafio

Este documento fixa o formato de `data` dos dois eventos que pertencem ao produto do desafio. O dono dos dois é o produto, e não um bloco: os blocos não conhecem esses campos, só os caminhos que a configuração aponta. O documento existe porque os exemplos, os READMEs e as configurações de `ingestao`, `distribuidor`, `comunicacao` e `desafio/` são escritos em separado e precisam falar do mesmo evento.

Os esquemas formais estão em `docs/eventos/`. Em caso de divergência, vale o arquivo de esquema.

O cenário é hipotético, e todo dado de exemplo é inventado.

## 1. `exemplo.analise.solicitada.v1`

O pedido no formato do domínio. A `ingestao` o monta pelo mapa de cada entrada e o entrega ao produto. É o argumento `pedido` da função `decidir`.

Esquema: `docs/eventos/exemplo.analise.solicitada.v1.schema.json`.

| Campo | Tipo | Sentido |
| :---- | :---- | :---- |
| `identificador` | texto | identificador do pedido na origem; vira o `subject` |
| `valor_centavos` | inteiro, de zero para cima | valor do pedido, em centavos |
| `canal_origem` | texto | por qual tópico o pedido chegou: `canal-a`, `canal-b` ou `canal-c` |
| `contato.email` | texto ou nulo | e-mail da pessoa |
| `contato.telefone` | texto ou nulo | telefone da pessoa |

```json
{
  "identificador": "pedido-0001",
  "valor_centavos": 12500,
  "canal_origem": "canal-a",
  "contato": { "email": "pessoa@example.com", "telefone": null }
}
```

- `canal_origem` não é o canal de comunicação. O canal de comunicação, `sms`, `whatsapp` ou `email`, só aparece no evento que a `comunicacao` publica.
- Os dois campos de `contato` sempre existem. Quando a origem não manda um deles, o mapa da `ingestao` usa a forma opcional, com padrão nulo.
- As três origens mandam o valor já em centavos, como inteiro. A `ingestao` não converte tipo, e uma origem que mandasse o valor de outro jeito ficaria fora do que o mapa resolve.

## 2. `exemplo.analise.decidida.v1`

O pedido com a decisão. É o objeto que o `servidor.py` do produto devolve à `ingestao`, com status 200, e que a `ingestao` publica em `analises.decididas` sem alterar. É o que o `distribuidor` e a `comunicacao` leem.

Esquema: `docs/eventos/exemplo.analise.decidida.v1.schema.json`.

| Campo | Tipo | Sentido |
| :---- | :---- | :---- |
| `identificador`, `valor_centavos`, `canal_origem`, `contato` | como no pedido | copiados do pedido, sem mudança |
| `decisao` | `aceito` ou `recusado` | a decisão, em texto |
| `motivo` | texto de 1 a 200 caracteres | o motivo, sem dado pessoal |

```json
{
  "identificador": "pedido-0001",
  "valor_centavos": 12500,
  "canal_origem": "canal-a",
  "contato": { "email": "pessoa@example.com", "telefone": null },
  "decisao": "aceito",
  "motivo": "dentro do limite"
}
```

Três decisões de formato, com o motivo de cada uma:

- **Objeto plano.** Os campos do pedido ficam no primeiro nível, e não dentro de um objeto `pedido`. Os caminhos nas configurações ficam curtos e iguais antes e depois da decisão: `$.identificador`, `$.contato.email`.
- **`decisao` é texto, e não booleano.** A função do leitor devolve `Decisao(aceito=True, motivo=...)`, e a conversão é do `servidor.py`: `aceito` verdadeiro vira `"aceito"`, falso vira `"recusado"`. O texto pode ser escrito dentro de uma mensagem, e o modelo da `comunicacao` recusa booleano. O texto também admite um terceiro valor no futuro, numa `v2`, sem mudar o tipo do campo.
- **O contato viaja no evento de decisão.** A `comunicacao` precisa dele. O `distribuidor` não o copia para o analítico nem para o contábil: tirar o dado pessoal é trabalho do mapa de cada destino.

## 3. Caminhos usados nas configurações de exemplo

Todo exemplo, em qualquer pasta, usa estes caminhos sobre o evento de decisão:

| Uso | Caminho |
| :---- | :---- |
| condição de destino aceito, no `distribuidor` | `{ "caminho": "$.decisao", "igual": "aceito" }` |
| condição de regra, na `comunicacao` | `{ "caminho": "$.decisao", "igual": "recusado" }` e `"aceito"` |
| destinatário de e-mail | `$.contato.email` |
| destinatário de SMS e de WhatsApp | `$.contato.telefone` |
| referência do lançamento contábil | `$.identificador` |
| valor | `$.valor_centavos` |
| instante da decisão | `@.time` |

## 4. Os outros eventos do fluxo

| `type` | Quem publica | Formato de `data` |
| :---- | :---- | :---- |
| o de cada origem, por exemplo `exemplo.canal-a.pedido.recebido.v1` | `publicar_exemplos.py`, no lugar dos sistemas de origem | livre; cada origem tem o seu, e é isso que o mapa da `ingestao` resolve |
| `exemplo.contabil.lancamento.solicitado.v1` | `distribuidor` | o resultado do mapa do destino `contabil` |
| `exemplo.analise.registrada.v1` | `distribuidor` | o resultado do mapa do destino `analitico` |
| `exemplo.comunicacao.solicitada.v1` | `comunicacao` | fixo, definido em `blocos/comunicacao/contrato/asyncapi.json` |

Os formatos de origem dos três tópicos de entrada são inventados, diferentes entre si na forma, e trazem o valor em centavos inteiros. `canal-a` usa `pedido.id`, `pedido.valor`, `cliente.email` e `cliente.celular`; `canal-b` é plano, com `numero`, `total_centavos`, `email` e `fone`; `canal-c` usa `solicitacao.codigo`, `solicitacao.resumo.montante`, `solicitante.meios.correio-eletronico` e `solicitante.meios.telefone`.
