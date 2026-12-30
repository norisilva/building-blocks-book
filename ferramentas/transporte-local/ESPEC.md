# ESPEC: transporte-local

Ferramenta de desenvolvimento. Não é building block: não tem descritor, não entra no catálogo e não deve ir para produção.

Leia antes: `docs/CONTRATO-DO-TRANSPORTE.md`, que é o contrato que esta ferramenta cumpre, e `docs/ARQUITETURA.md`, seções 7.4 a 7.10.

## O que faz

Oferece tópicos, assinaturas, confirmação, reentrega e mensagens mortas sobre HTTP, guardando tudo em um arquivo SQLite. Existe para que os blocos rodem nesta máquina sem broker. Cumpre `docs/CONTRATO-DO-TRANSPORTE.md`.

## O que não faz

- Não é broker de produção: um processo, um arquivo, sem réplica.
- Não autentica nem autoriza.
- Não garante ordem, não filtra, não deduplica e não oferece transação.
- Não apaga mensagem antiga. O arquivo cresce até alguém removê-lo.
- Não guarda o motivo da rejeição com atraso. Guarda só o da rejeição definitiva e o do limite de entregas.
- Não converte envelope. Só aceita evento já em CloudEvents.

## Contrato

`contrato/openapi.json` (OpenAPI 3.1). O texto explicativo é `docs/CONTRATO-DO-TRANSPORTE.md`.

## Configuração

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `TRANSPORTE_PORTA` | 8090 | porta HTTP; 0 pede porta livre |
| `TRANSPORTE_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_DADOS` | `dados-locais` | pasta do arquivo `transporte.sqlite` |

Não há arquivo de configuração. Como rodar, a partir de `ferramentas/transporte-local`: `python -m transporte_local`.

## Projeto interno

- Pacote `transporte_local`, com três módulos: `armazem.py` (SQLite), `servidor.py` (rotas HTTP e validação) e `__main__.py`.
- Duas tabelas bastam: `mensagens` (tópico, posição, evento) e `entregas` (assinatura, mensagem, estado, visível a partir de, contagem, recibo, motivo).
- A publicação grava uma linha de entrega para cada assinatura existente do tópico, na mesma transação.
- A leitura escolhe as entregas pendentes e visíveis, marca o novo prazo e o novo recibo e soma a contagem, em uma transação.
- A reentrega não usa relógio de fundo: o prazo vencido é percebido na leitura seguinte. O desvio para as mensagens mortas acontece nesse mesmo momento.
- O servidor atende em várias linhas de execução, e o acesso ao SQLite passa por uma trava única. Simplicidade vale mais que vazão.
- A espera da leitura é uma repetição com pausa curta até o prazo.
- Toda duração é número e aceita fração. O relógio do armazém entra por parâmetro, para o teste controlar o tempo.
- O servidor segue `docs/ARQUITETURA.md`, seção 7.7: `request_queue_size` de 64, reuso de endereço desligado no Windows, linha de anúncio e código 3 se a porta está ocupada.
- A versão é a constante `VERSAO`, no `__init__.py` do pacote, e é o que `/saude` responde, com `bloco` igual a `transporte-local`.
- `/saude` segue `docs/CONTRATO-DO-TRANSPORTE.md`, seção 6: `contadores.mortas` e a lista `assinaturas` são lidos do armazenamento.
- O corpo JSON tem no máximo 100 níveis de aninhamento, bem abaixo do limite de recursão do Python. Sem isso, um evento aceito na publicação poderia falhar na leitura e travar a assinatura.
- A espera pelo arquivo tem prazo único de 2 segundos por acesso, que soma a fila da trava interna e a trava de outro programa.
- O corpo do pedido tem 10 segundos para chegar inteiro, e a conexão parada é encerrada em 30.
- Falha inesperada responde 500 e desfaz a leitura em curso.
- Tamanho: cerca de 600 linhas físicas de código de produção. A meta inicial, de 300, não coube com a validação, os prazos e as contagens de diagnóstico.

## Como falha

| Falha | Efeito | O que quem usa faz |
| :---- | :---- | :---- |
| Processo fora do ar | Publicar, ler e confirmar falham por conexão recusada | O bloco entra em `degradado`, tenta de novo com pausa crescente e não perde mensagem, porque só confirma o que terminou |
| Processo reiniciado | Nada se perde: o estado está no arquivo. Recibo emitido antes continua válido até o prazo | Nada |
| Arquivo apagado | Tópicos, assinaturas e mensagens somem | Os blocos recriam a assinatura ao iniciar. As mensagens não voltam |
| Disco cheio ou arquivo travado | Resposta 500; com trava, `/saude` responde 503, mesmo que ela só impeça a escrita | Igual a processo fora do ar |

## Critérios de aceite

Valem também os critérios comuns `C1` a `C6` de `docs/ARQUITETURA.md`, seção 7.10.

1. Publicar um evento válido responde 202, com `posicao` crescente por tópico e `assinaturas` igual ao número de assinaturas existentes; em tópico sem assinatura, `assinaturas` é zero.
2. Publicar corpo que não é JSON responde 400 `corpo-malformado`; evento sem `specversion`, `id`, `source` ou `type`, ou com atributo opcional fora do tipo do OpenAPI, responde 400 `evento-invalido`.
3. Publicar corpo acima de 256 KiB responde 413 e nada é gravado.
4. Nome de tópico ou de assinatura fora do padrão responde 400 `nome-invalido`.
5. Criar assinatura responde 201 na primeira vez e 200 nas seguintes, sem duplicar nem perder mensagens pendentes, e devolve `max_entregas` e `visibilidade_segundos` em vigor. Valor fora do intervalo responde 422.
6. Uma assinatura recebe as mensagens publicadas depois de criada e não recebe as anteriores.
7. Duas assinaturas do mesmo tópico recebem, cada uma, a própria cópia de cada mensagem.
8. Ler devolve no máximo `max` mensagens, cada uma com `recibo`, `entregas` e `evento` igual ao publicado.
9. Mensagem lida e não confirmada não aparece em outra leitura da mesma assinatura antes do fim do prazo de visibilidade.
10. Depois do prazo, a mensagem volta a ser entregue, com `entregas` somado de um e recibo diferente.
11. Mensagem confirmada não é entregue de novo. Confirmar com recibo vencido ou inexistente o devolve em `desconhecidos`, com status 200.
12. Rejeitar com `atraso_segundos` devolve a mensagem só depois do atraso; atraso com fração de segundo é aceito.
13. Rejeitar com `definitivo` verdadeiro leva a mensagem direto para as mortas, com o `motivo` informado. O `motivo` de rejeição com atraso não aparece em lugar nenhum.
14. Mensagem entregue `max_entregas` vezes e não confirmada vai para as mortas com o motivo `limite de entregas` e não é mais entregue.
15. A listagem de mortas traz `posicao`, `entregas`, `motivo`, `morta_em` e `evento`.
16. O reenvio de uma morta a torna disponível de novo, com `entregas` em zero, e responde 204; posição inexistente responde 404.
17. Ler de assinatura inexistente responde 404.
18. Ler sem mensagens e com `espera_segundos` maior que zero espera e devolve lista vazia; se uma mensagem chega durante a espera, ela é devolvida antes do prazo.
19. Depois de reiniciar o processo sobre o mesmo arquivo, mensagens pendentes, assinaturas e mortas continuam lá.
20. `GET /saude` responde 200 com `bloco` igual a `transporte-local`, `versao` igual a `VERSAO`, `estado`, `pronto`, `contadores.mortas` com o total e a lista `assinaturas`, com `pendentes`, `em_processamento` e `mortas` de cada uma; `GET /v1/topicos` traz as contagens por tópico e assinatura.
21. Todo erro responde com `application/problem+json`, e o `detail` não repete o corpo recebido.
22. Evento com `data` em texto acentuado é devolvido igual na leitura, e o arquivo SQLite guarda o texto em UTF-8.
23. Vinte publicações simultâneas, cada uma em uma conexão, respondem 202, com vinte posições diferentes.
24. Corpo com mais de 100 níveis de aninhamento responde 400 `corpo-malformado`; no limite, o evento é aceito e lido.
25. Corpo mais curto que o `Content-Length`, ou que não chega no prazo, responde 400 `corpo-malformado` e nada muda.
26. Com o arquivo travado por outro programa, para escrita ou por inteiro, pedidos simultâneos respondem 500 sem somar as esperas, e `/saude` responde 503.
27. Falha inesperada durante a leitura responde 500 `falha-interna` e não gasta entrega.
