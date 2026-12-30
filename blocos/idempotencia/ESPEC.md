# ESPEC: idempotencia

Forma: serviço de rede. Porta padrão 8120. Com Terraform.

Leia antes: `docs/ARQUITETURA.md`, seções 7.2 a 7.10. O que está lá vale aqui e não é repetido.

## O que faz

Guarda o estado de chaves de processamento e responde, de forma atômica, se uma chave é nova, está em andamento ou já foi concluída. Quem recebe a mesma mensagem duas vezes pergunta antes de agir e evita repetir o efeito.

Uma chave passa por três estados:

```
(nao existe) --reservar--> em_andamento --concluir--> concluida --(validade)--> (nao existe)
                               |
                               +--liberar ou fim do prazo da reserva--> (nao existe)
```

## O que não faz

- Não guarda o resultado do processamento, só o estado da chave.
- Não garante exatamente uma vez. Reduz a janela de duplicidade ao intervalo entre o efeito e a conclusão.
- Não decide o que é a chave. Quem chama monta a chave e responde por ela ser única.
- Não separa consumidores. Quem chama põe o próprio nome no começo da chave.
- Não replica dados nem roda em mais de uma instância sobre o mesmo arquivo.

## Descritor

`bloco.json` é o exemplo completo de `docs/ARQUITETURA.md`, seção 7.2.

## Contrato

`contrato/openapi.json` (OpenAPI 3.1).

| Rota | Efeito | Respostas |
| :---- | :---- | :---- |
| `PUT /v1/chaves/{chave}` | reserva | `201` `{"estado": "em_andamento", "dono": "...", "expira_em": "..."}` se a chave era nova; `200` `{"estado": "concluida", "expira_em": "..."}` se já foi concluída; `409` `{"estado": "em_andamento", "expira_em": "..."}` se outra reserva está de pé |
| `POST /v1/chaves/{chave}/conclusao` | marca como concluída | `204`; `404` se a chave não existe ou a reserva venceu; `409` se o `dono` não é o da reserva |
| `DELETE /v1/chaves/{chave}?dono=...` | libera a reserva | `204` se liberou ou se a chave não existe; `409` se a chave já está concluída ou se o `dono` não é o da reserva |
| `GET /v1/chaves/{chave}` | consulta | `200` com `estado` e `expira_em`, sem o `dono`; `404` |
| `GET /saude` | saúde | `200` ou `503` |

O corpo da reserva é opcional:

```json
{ "reserva_segundos": 60, "validade_segundos": 86400 }
```

- `reserva_segundos`: por quanto tempo a reserva vale sem conclusão. Passado esse prazo, a chave volta a ser nova. Protege contra quem reservou e caiu. Padrão 60, número entre 0,1 e 3600.
- `validade_segundos`: por quanto tempo a chave concluída é lembrada, contado a partir da conclusão. Padrão 86400, número entre 1 e 2592000. O valor é guardado na reserva e usado na conclusão.
- A chave tem de 1 a 200 caracteres, do conjunto `A-Z a-z 0-9 . _ : -`.
- A resposta `409` da reserva traz `Retry-After` com os segundos que faltam para a reserva vencer, em inteiro arredondado para cima, no mínimo 1.

O dono da reserva. A resposta `201` traz `dono`, um identificador sorteado pelo serviço, que só quem reservou conhece. A conclusão o recebe no corpo, `{"dono": "..."}`, e a liberação, no parâmetro `dono` da URL. Sem ele, quem perdeu o prazo da própria reserva poderia concluir ou liberar a reserva que outro fez depois, com a mesma chave.

- Conclusão ou liberação sem `dono` responde `422`.
- Conclusão com campo além de `dono` responde `422`, com `corpo-malformado`.
- `dono` diferente do da reserva de pé responde `409`, e a reserva não muda.
- Concluir de novo uma chave já concluída, com o mesmo `dono`, responde `204`: a operação é idempotente. Com outro `dono`, `409`.
- O `dono` não aparece na consulta nem no log.

A reserva é atômica: de duas chamadas simultâneas com a mesma chave nova, exatamente uma recebe `201`.

Erros, no formato de `docs/ARQUITETURA.md`, seção 7.4, com `type` `urn:bloco:idempotencia:erro:<codigo>`: `chave-invalida` (400), `corpo-malformado` (400; 413 para corpo maior que 4096 bytes; 422 para campo desconhecido na conclusão; o status da biblioteca, como 501, para pedido HTTP que ela recusa), `prazo-invalido` (422), `dono-ausente` (422), `nao-encontrada` (404), `ja-concluida` (409), `dono-diferente` (409), `armazenamento-indisponivel` (503). As respostas `200`, `201` e `409` da reserva não são erro e usam `application/json`.

## Configuração

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `IDEMPOTENCIA_PORTA` | 8120 | porta HTTP |
| `IDEMPOTENCIA_HOST` | 127.0.0.1 | interface |
| `IDEMPOTENCIA_DADOS` | `dados-locais` | pasta do arquivo `chaves.sqlite` |

Não há arquivo de configuração.

## Projeto interno

- `armazem.py`: a interface de armazenamento, com quatro operações (`reservar`, `concluir`, `liberar`, `consultar`), e a implementação sobre SQLite. A atomicidade vem de uma escrita condicional dentro de uma transação. Cada operação grava e fecha a transação: nada depende de rotina de saída.
- `servidor.py`: as rotas.
- `__main__.py`.
- O relógio entra por parâmetro, para o teste controlar o tempo.
- O servidor segue `docs/ARQUITETURA.md`, seção 7.7: várias linhas de execução, `request_queue_size` de 64 e reuso de endereço desligado no Windows. O acesso ao SQLite passa por uma trava única.
- A chave vencida é apagada na operação seguinte que tocar nela, e uma limpeza simples roda ao iniciar. Não há rotina de fundo.
- Tamanho: 384 linhas não vazias. A meta inicial era 300. A diferença fica porque metade do código, 194 linhas, é a porta HTTP, com a validação e as respostas de erro do contrato, e outras 127 são o armazenamento, separado para poder ser trocado. Juntar os dois economizaria poucas linhas e aumentaria o custo de saída.

## Terraform

`terraform/` provisiona, em um provedor de nuvem pública, uma tabela de chave e valor para substituir o arquivo SQLite.

- Entradas: nome da tabela e rótulos.
- Recursos: a tabela, com a chave como identificador, cobrança por uso e expiração nativa ligada ao campo `expira_em`; e uma política de leitura e escrita condicional para a identidade do bloco.
- Saídas: o nome e o identificador da tabela e o identificador da política.
- `terraform/EXCECAO.md` registra o provedor, o motivo e o custo de saída, como em `docs/ARQUITETURA.md`, seção 5.
- `terraform/exemplo/` é uma configuração raiz mínima: chama o módulo com um nome de tabela de exemplo e mostra as saídas. É ela que se aplica no emulador.

Nenhuma linha deste bloco usa o que o módulo cria. A implementação de `armazem.py` para essa tabela não está escrita, porque exigiria o kit do provedor ou assinatura de pedido feita à mão (`docs/ARQUITETURA.md`, seção 4). O módulo mostra o que o bloco precisa fora do modo local e não o torna pronto para a nuvem. O README abre a seção de Terraform com essa frase.

A expiração nativa de tabelas desse tipo costuma atrasar; por isso a implementação futura precisa comparar `expira_em` na leitura, como a de SQLite faz.

O Terraform e o emulador existem nesta máquina, fora do PATH. Os caminhos e os comandos estão em `docs/AMBIENTE-DE-CONSTRUCAO.md`.

## Como falha

Este é o bloco em que a concentração de risco é mais nítida. Uma instância atende vários produtos, e quem a consulta o faz no caminho de cada mensagem. Se ela cai, todos os consumidores são atingidos no mesmo instante.

| Falha | Efeito | Isolamento | O que o consumidor faz |
| :---- | :---- | :---- | :---- |
| Processo fora do ar | Ninguém consegue reservar | O bloco não chama ninguém; a falha não se propaga para além de quem o consulta | Decide antes, na própria configuração: parar o fluxo até o bloco voltar, sem risco de duplicidade, ou seguir sem a verificação e marcar o evento. Na `ingestao`, é o campo `se_indisponivel` |
| Processo lento | Cada mensagem do consumidor fica mais lenta | Nenhum no servidor | Usa prazo curto na chamada e trata o estouro como indisponibilidade |
| Consumidor reserva e cai | A chave fica em andamento | A reserva vence em `reserva_segundos` e a chave volta a ser nova | Nada. A reentrega da mensagem encontra a chave livre |
| Consumidor perde o prazo da reserva e conclui ou libera tarde | Sem proteção, atingiria a reserva que outro fez depois | O `dono` não confere, e a resposta é `409`, ou `404` se ninguém reservou de novo | Usa prazo de reserva maior que o tempo do próprio processamento. Trata `404` e `409` da conclusão como aviso: o efeito já foi feito |
| Consumidor faz o efeito e cai antes de concluir | A reserva vence e o efeito é repetido na reentrega | Nenhum: é o limite do desenho | Mantém o efeito idempotente, ou aceita a janela |
| Arquivo perdido | Todas as chaves somem, e mensagens reentregues são tratadas como novas | Nenhum | Trata como o caso anterior, em escala maior. Por isso o `id` dos eventos derivados é determinístico |
| Arquivo travado por outro processo | Responde 503 depois da espera do SQLite: 1 s pedido, cerca de 1,8 s medido no Windows | Nenhum: os pedidos simultâneos esperam em fila | O mesmo que com o processo fora do ar |
| A resposta `201` se perde | A chave fica em andamento, e ninguém conhece o `dono` | A reserva vence em `reserva_segundos` | Recebe `409` com `Retry-After` e tenta de novo depois do prazo |
| Um consumidor enche o armazenamento | O disco cresce | A validade limita o crescimento | Usa validade proporcional à janela de reentrega da origem |
| Versão com defeito na instância compartilhada | O erro chega a todos os consumidores de uma vez | Nenhum dentro do bloco | A troca de versão passa primeiro por um consumidor de menor risco |

O bloco não escolhe pelo consumidor entre parar e seguir. Parar protege contra o efeito duplicado e custa disponibilidade; seguir faz o contrário. A resposta depende do efeito: um lançamento contábil e uma mensagem de aviso não pedem a mesma escolha.

## Critérios de aceite

Valem também os critérios comuns `C1` a `C6` de `docs/ARQUITETURA.md`, seção 7.10.

1. Reservar chave nova responde 201 com `em_andamento`, `dono` não vazio e `expira_em`.
2. Reservar a mesma chave de novo, antes do fim da reserva, responde 409 com `em_andamento`, sem `dono`, e `Retry-After` inteiro maior que zero.
3. Depois de `reserva_segundos` sem conclusão, reservar a mesma chave responde 201, com outro `dono`.
4. Concluir uma chave reservada, com o `dono` certo, responde 204; reservar depois disso responde 200 com `concluida`.
5. Concluir chave inexistente, ou com a reserva vencida, responde 404.
6. Depois de `validade_segundos`, contados da conclusão, a chave concluída volta a ser nova: reservar responde 201.
7. Liberar uma chave reservada, com o `dono` certo, responde 204, e a reserva seguinte responde 201.
8. Liberar chave inexistente responde 204; liberar chave concluída responde 409.
9. Concluir ou liberar com `dono` diferente responde 409 e não muda a reserva; sem `dono`, 422.
10. Quem perdeu o prazo não atinge a reserva seguinte: A reserva, o prazo vence, B reserva a mesma chave, A tenta concluir e liberar com o próprio `dono` e recebe 409 nas duas; a reserva de B continua de pé.
11. Concluir duas vezes com o mesmo `dono` responde 204 nas duas.
12. Consultar devolve `estado` e `expira_em`, sem `dono`; chave inexistente ou vencida responde 404.
13. Vinte reservas simultâneas da mesma chave nova, cada uma em uma conexão: exatamente uma recebe 201, as outras recebem 409, e nenhuma conexão é recusada.
14. Chave com caractere fora do conjunto ou com mais de 200 caracteres responde 400.
15. `reserva_segundos` ou `validade_segundos` fora do intervalo responde 422; corpo ausente usa os padrões; prazo com fração é aceito.
16. Depois de reiniciar o processo sobre o mesmo arquivo, a chave concluída continua concluída, e a reserva de pé continua de pé, com o mesmo `dono`.
17. Chaves diferentes não interferem entre si.
18. `GET /saude` responde 200 com `estado`, `versao`, `pronto` e os contadores `reservas`, `repetidas`, `conclusoes` e `liberacoes`; com o armazenamento ilegível, responde 503.
19. Todo erro responde com `application/problem+json`, com um dos códigos listados no contrato.
20. O log não registra a chave inteira nem o `dono`, só um resumo da chave, porque ela pode conter identificador de negócio.

Terraform:

21. `terraform/EXCECAO.md` existe e traz provedor, motivo e custo de saída, e o `bloco.json` repete os três em `portabilidade.excecao`.
22. O módulo declara as entradas e as saídas listadas nesta ESPEC, e `validate` passa em `terraform/` e em `terraform/exemplo/`.
23. `apply` de `terraform/exemplo/` no emulador termina sem erro; a linha de comando do provedor mostra a tabela, com a chave como identificador e a expiração ligada ao campo `expira_em`; `destroy` remove tudo. O README registra os comandos, a data e o resultado de cada passo, e diz que o emulador não cobra permissão.
24. O README diz, na abertura da seção de Terraform, que nenhuma linha do bloco usa o que o módulo cria.

Os critérios 21 a 24 não são testes de `unittest`: são conferência registrada no README. Se o emulador não subir, o README diz "não testado" e traz o erro exato.
