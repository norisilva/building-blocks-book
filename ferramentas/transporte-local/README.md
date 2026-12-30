# transporte-local

Tópicos, assinaturas, confirmação, reentrega e mensagens mortas sobre HTTP, gravados em um arquivo SQLite. Serve para rodar os blocos deste repositório em uma máquina só, sem broker. Cumpre o [contrato do transporte](../../docs/CONTRATO-DO-TRANSPORTE.md).

É ferramenta de desenvolvimento, e não building block: não tem descritor, não entra no catálogo e não deve ir para produção.

## O que não faz

- Não tem réplica: é um processo e um arquivo.
- Não autentica nem autoriza. Por isso escuta só em `127.0.0.1` por padrão. Em ambiente compartilhado, a autenticação teria de vir da plataforma.
- Não garante ordem, não filtra, não deduplica e não oferece transação.
- Não apaga mensagem antiga. O arquivo cresce até alguém removê-lo.
- Não guarda mensagem para assinatura futura: quem assina depois não recebe o que veio antes.
- Não guarda o motivo da rejeição com atraso, só o da definitiva e o do limite de entregas.

## Como rodar

Precisa de Python 3.11 ou mais novo, sem instalar nada. A partir desta pasta:

```
python -m transporte_local
```

A linha de anúncio sai no stderr quando a porta está aberta:

```
{"quando": "2026-12-30T02:06:11Z", "nivel": "info", "bloco": "transporte-local", "mensagem": "escutando", "host": "127.0.0.1", "porta": 8090}
```

## Como configurar

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `TRANSPORTE_PORTA` | `8090` | porta HTTP; `0` pede uma porta livre, informada na linha de anúncio |
| `TRANSPORTE_HOST` | `127.0.0.1` | interface |
| `TRANSPORTE_DADOS` | `dados-locais` | pasta do arquivo `transporte.sqlite` |

Não há arquivo de configuração.

| Código de saída | Motivo |
| :---- | :---- |
| 1 | não conseguiu abrir o armazenamento |
| 2 | `TRANSPORTE_PORTA` inválida |
| 3 | não conseguiu abrir a porta, por exemplo porque já está ocupada |

## Exemplo

Executado em 29/12/2026, com Python 3.15.3 no Windows, pelo bash. As respostas são a saída real. O número depois de cada corpo é o status HTTP. Os comandos foram encurtados com a variável `A`, e o recibo muda a cada execução. Se o desafio estiver de pé, encerre-o antes: ele usa a mesma porta, e as mensagens do exemplo entrariam no transporte dele.

```
A=http://127.0.0.1:8090/v1/topicos/exemplo.pedidos/assinaturas/faturamento
```

Assinar antes de publicar:

```
curl -X PUT $A -d '{"max_entregas": 3, "visibilidade_segundos": 5}'

{"max_entregas": 3, "visibilidade_segundos": 5}
201
```

Publicar o arquivo `evento.json`, em UTF-8, com `{"specversion": "1.0", "id": "a-778", "source": "urn:exemplo", "type": "exemplo.pedido.criado.v1", "data": {"texto": "ação"}}`:

```
curl http://127.0.0.1:8090/v1/topicos/exemplo.pedidos/mensagens -H "Content-Type: application/cloudevents+json" --data-binary @evento.json

{"topico": "exemplo.pedidos", "posicao": 1, "assinaturas": 1}
202
```

Ler:

```
curl $A/leituras -d '{"max": 10, "espera_segundos": 2}'

{"mensagens": [{"recibo": "r-8661378772ad42238286cc06b24f758b", "entregas": 1, "evento": {"specversion": "1.0", "id": "a-778", "source": "urn:exemplo", "type": "exemplo.pedido.criado.v1", "data": {"texto": "ação"}}}]}
200
```

Confirmar, e confirmar de novo com o mesmo recibo:

```
curl $A/confirmacoes -d '{"recibos": ["r-8661378772ad42238286cc06b24f758b"]}'

{"confirmados": ["r-8661378772ad42238286cc06b24f758b"], "desconhecidos": []}
200

{"confirmados": [], "desconhecidos": ["r-8661378772ad42238286cc06b24f758b"]}
200
```

Conferir a saúde:

```
curl http://127.0.0.1:8090/saude

{"bloco": "transporte-local", "versao": "1.0.0", "estado": "ok", "pronto": true, "contadores": {"publicadas": 1, "mortas": 0}, "assinaturas": [{"topico": "exemplo.pedidos", "assinatura": "faturamento", "pendentes": 0, "em_processamento": 0, "mortas": 0}]}
200
```

Ler de uma assinatura que não existe:

```
curl http://127.0.0.1:8090/v1/topicos/exemplo.pedidos/assinaturas/outra/leituras -d '{}'

{"type": "urn:ferramenta:transporte-local:erro:nao-encontrado", "title": "nao encontrado", "status": 404, "detail": "assinatura ou posição inexistente"}
404
```

Com o processo encerrado:

```
curl: (7) Failed to connect to 127.0.0.1:8090 after 2043 ms: Could not connect to server
```

As rotas de rejeição, de mensagens mortas e de reenvio estão no [OpenAPI](contrato/openapi.json).

## Como falha e o que o consumidor faz

Todos os blocos passam por este processo. Se ele cai, a troca de eventos para para todos ao mesmo tempo. O isolamento fica do lado de quem usa: publicar de novo o que não recebeu `202` e só confirmar o que terminou.

| Falha | O que acontece | O que o consumidor faz |
| :---- | :---- | :---- |
| Processo fora do ar | conexão recusada em toda operação | Tenta de novo com pausa crescente. Mensagem sem confirmação volta depois do prazo |
| Processo reiniciado | assinaturas, pendentes, mortas e recibos ainda no prazo continuam; o contador `publicadas` volta a zero | Tenta de novo o pedido que caiu |
| Conexão cai ao publicar | a mensagem pode ter sido gravada ou não | Publica de novo com o mesmo `id`. Quem lê trata a repetição |
| Conexão cai durante a leitura | se o servidor percebe a queda, a entrega não é gasta e a mensagem volta na hora. Se a resposta já tinha saído para a rede, ele não percebe: a mensagem volta depois do prazo, com uma entrega a mais | Lê de novo |
| Consumidor não confirma no prazo | a mensagem volta com outro recibo; no limite de entregas, vai para as mortas. O desvio só ocorre na leitura seguinte: se ninguém lê, ela continua em `pendentes` e não aparece em `/mortas` | Trata `desconhecidos` como aviso e aceita repetição. Depois de corrigir a causa, reenvia a morta |
| Arquivo travado por outro programa | `500 falha-interna` depois de cerca de 2 segundos, também com pedidos simultâneos; `/saude` responde `503 indisponivel`, mesmo que a trava só impeça a escrita; volta sozinho quando a trava sai | Igual a processo fora do ar |
| Corpo do pedido não chega inteiro em 10 segundos | `400 corpo-malformado`, nada é gravado e a conexão fecha | Envia o pedido de novo |
| Erro inesperado no processo | `500 falha-interna`; se era leitura, a entrega não é gasta | Tenta de novo com pausa crescente |
| Disco cheio | o erro do SQLite vira `500 falha-interna`, pelo mesmo caminho do arquivo travado. Não foi testado com disco cheio de verdade | Igual a processo fora do ar |
| Arquivo apagado com o processo parado | tópicos, assinaturas e mensagens somem; ler responde `404` | Assina de novo. As mensagens não voltam |

Os erros seguem a tabela da seção 7 do contrato do transporte, em `application/problem+json`, e o `detail` não repete o corpo recebido. Dois códigos ainda não estão naquela tabela: `metodo-nao-permitido` (405) e `pedido-invalido`, para pedido HTTP que a biblioteca recusa antes das rotas.

O evento tem no máximo 256 KiB e 100 níveis de aninhamento, contando o próprio evento. Os atributos opcionais descritos no OpenAPI, como `time`, `subject` e `entregas`, têm o tipo conferido; os de extensão passam sem conferência.

## Versão e evolução do contrato

A versão atual é `1.0.0`. Ela está em `VERSAO`, no pacote, e aparece em `/saude`. Campo opcional novo é mudança compatível. Remover campo, mudar tipo ou mudar sentido quebra o contrato e sobe o primeiro número. O histórico está no [CHANGELOG](CHANGELOG.md).

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Os testes sobem o processo de verdade, em porta livre e pasta temporária. Rodadas de 29/12/2026, no Windows:

| Python | Testes | Resultado |
| :---- | :---- | :---- |
| 3.15.3 | 45 | `OK` |
| 3.11.9 | 45 | `OK` |

Em Linux, os testes desta pasta passaram em contêiner `python:3.11-slim`, pelo `testar.py`. O [README da raiz](../../README.md) diz o que mais foi rodado lá.
