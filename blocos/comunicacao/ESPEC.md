# ESPEC: comunicacao

Forma: capacidade orientada a eventos. Porta padrão 8140, só para saúde. Sem Terraform.

Leia antes: `docs/ARQUITETURA.md`, seções 7.2 a 7.10, e `docs/CONTRATO-DO-TRANSPORTE.md`. O que está lá vale aqui e não é repetido. O evento usado nos exemplos está em `docs/EVENTOS-DO-DESAFIO.md`, seção 2.

## O que faz

Lê eventos de um tópico, escolhe o modelo de mensagem pela regra configurada, preenche o modelo para cada canal e publica um pedido de envio por canal no tópico de comunicações. No desafio, transforma cada decisão em um pedido de SMS, de WhatsApp ou de e-mail.

Para cada evento lido:

1. encontra a primeira regra cuja condição o evento satisfaz;
2. para cada canal da regra, lê o destinatário e preenche o modelo;
3. publica um evento por canal;
4. confirma a mensagem.

Todos os canais são preenchidos antes da primeira publicação. Se um falha, nenhum é publicado.

## O que não faz

- Não envia SMS, WhatsApp nem e-mail. Publica o pedido; quem envia é outro sistema, que lê o tópico de comunicações.
- Não guarda preferência de contato, consentimento nem lista de bloqueio.
- Não monta HTML. O corpo é texto simples.
- Não tem laço, condição nem cálculo dentro do modelo. O modelo só substitui campos.
- Não traduz nem escolhe idioma.
- Não repete o envio nem controla horário.

## Descritor

`bloco.json` segue `docs/ARQUITETURA.md`, seção 7.2. `forma` é `capacidade-orientada-a-eventos`, `usa` é vazio, e `contratos`, `proposito` e o mínimo de `palavras_chave` são os da tabela daquela seção.

## Contrato

- `contrato/configuracao.schema.json`: o arquivo de configuração e o arquivo `modelo.json` de cada modelo.
- `contrato/asyncapi.json`: o que o bloco lê e o que publica (AsyncAPI 3.0).

### Os modelos

Cada modelo é uma pasta dentro de `modelos_dir`:

```
modelos/
  analise-recusada/
    modelo.json        { "versao": "1.2.0", "canais": ["sms", "email"] }
    sms.txt
    email.txt
```

- `modelo.json` diz a versão do modelo e os canais que ele tem. Para cada canal declarado existe o arquivo `<canal>.txt`. Os canais aceitos são `sms`, `whatsapp` e `email`.
- Os canais de uma regra precisam estar entre os canais declarados no `modelo.json` do modelo que ela cita. A regra pode usar menos canais do que o modelo tem, e nunca um que ele não tem. Isso é conferido ao iniciar.
- O texto usa `{{caminho}}` para cada campo, com a notação de caminho de `docs/ARQUITETURA.md`, seção 7.3: `{{$.identificador}}` lê de `data`, e `{{@.subject}}`, do envelope. Espaços dentro das chaves são ignorados: `{{ $.identificador }}` vale o mesmo.
- O que está entre `{{` e `}}` e não é um caminho válido, como `{{nome}}`, é erro do modelo, apontado ao iniciar. Chave aberta sem fechar passa como texto.
- No arquivo de e-mail, a primeira linha é `Assunto: ...`, seguida de uma linha em branco e do corpo. O assunto também aceita campos. Assunto preenchido com quebra de linha é erro, porque poderia virar outro cabeçalho no sistema de envio.
- Campo ausente no evento é erro. O bloco não publica mensagem com lacuna.
- Valor que não é texto nem número é erro. O bloco não escreve objeto, lista, booleano nem nulo dentro de mensagem. Número é escrito como o JSON o escreve.
- O texto preenchido de SMS tem limite configurável, com padrão de 160 caracteres. Acima do limite é erro, e não corte.

Leitura dos arquivos, para que o mesmo modelo dê o mesmo texto em qualquer sistema:

- Os arquivos são lidos como texto, com `encoding="utf-8-sig"`, e toda quebra de linha vira `\n`. Um arquivo salvo com `\r\n` produz o mesmo texto que um salvo com `\n`.
- As quebras de linha do fim do arquivo são removidas. As do meio ficam.
- O limite de SMS conta os caracteres do texto já preenchido, depois dessas duas regras, com `len()`. A quebra de linha do meio conta como um caractere.

A versão do modelo é do modelo, e não do bloco. Quem mantém o texto pode ser um time diferente de quem mantém o bloco, e o evento publicado diz qual versão foi usada.

### O evento publicado

É um evento derivado, pela tabela de `docs/ARQUITETURA.md`, seção 7.3. O que é próprio deste bloco:

| Atributo | Valor |
| :---- | :---- |
| `id` | `identificador("comunicacao", <source da origem>, <id da origem>, <modelo>, <canal>)` |
| `source` | `urn:bloco:comunicacao:<assinatura>` |
| `type` | o `tipo` configurado em `saida` |
| `time` | o instante em que o pedido foi montado |
| `subject`, `correlacao`, `traceparent`, `duplicidadeverificada` | como na tabela comum |
| `origemtopico`, `origemid` | `origem.topico` e o `id` do evento lido |
| `data.canal` | `sms`, `whatsapp` ou `email` |
| `data.destinatario` | o valor lido do caminho configurado para o canal, como texto |
| `data.assunto` | só em e-mail |
| `data.corpo` | o texto preenchido |
| `data.modelo`, `data.versao_modelo` | qual modelo gerou o texto |

### Publicação sem assinante

Vale `docs/CONTRATO-DO-TRANSPORTE.md`, seção 3. O campo `saida.sem_assinante` tem padrão `recusar`: se o transporte responde `assinaturas` igual a zero, o bloco trata como falha temporária, não confirma a mensagem de origem, rejeita com atraso e entra em pausa. Com `seguir`, considera publicado. Nos dois casos escreve o log de aviso e soma em `sem_assinante`. Resposta sem o campo `assinaturas` conta como publicada.

### Pausa

A pausa é a de `docs/ARQUITETURA.md`, seção 7.4. A única dependência é o transporte, e a sonda é a própria leitura.

Depois de uma falha temporária, e até uma mensagem ser confirmada, o bloco lê com `max` igual a 1. Assim, uma mensagem que sempre falha não gasta as entregas das outras: as que estavam no mesmo lote perdem só aquela entrega.

A proteção vale para uma só mensagem ruim, com `max_entregas` de 2 ou mais e enquanto o processo não reinicia. A marca da leitura unitária vive só em memória, e o reinício devolve a leitura a `leitura.max`. As boas que vêm depois da ruim no lote vão para as mortas quando há um reinício em cada uma das primeiras `max_entregas` menos 1 pausas: um com `max_entregas` 2, quatro seguidos com 5. Queda durante o tratamento da ruim também conta. O código fica assim nesta versão, porque guardar a marca pediria estado em disco no bloco. `leitura.max` igual a 1 evita a perda. Se a saída não aceita nenhuma publicação, os mesmos reinícios levam o lote inteiro para as mortas, sem nenhuma ruim, e `leitura.max` igual a 1 só reduz a perda.

A proteção tem dois limites, e o README os repete:

- vale para uma mensagem ruim. Com várias, intercaladas com boas, cada confirmação devolve a leitura a `leitura.max`, a ruim seguinte falha, e as boas de trás perdem mais uma entrega. Parte delas pode ir para as mortas sem ter falhado. `leitura.max` igual a 1 evita a perda em lote, ao preço de mais leituras;
- pede `transporte.max_entregas` de 2 ou mais. Com 1, a falha manda para as mortas a mensagem que falhou e todas as que vinham depois dela no lote.

## Configuração

Arquivo JSON, em `--config` ou `COMUNICACAO_CONFIG`. Exemplo:

```json
{
  "assinatura": "comunicacao-exemplo",
  "transporte": { "url": "http://127.0.0.1:8090", "max_entregas": 5, "visibilidade_segundos": 30 },
  "origem": { "topico": "analises.decididas" },
  "saida": { "topico": "comunicacoes.envios", "tipo": "exemplo.comunicacao.solicitada.v1", "sem_assinante": "recusar" },
  "modelos_dir": "modelos",
  "destinatarios": {
    "sms": "$.contato.telefone",
    "whatsapp": "$.contato.telefone",
    "email": "$.contato.email"
  },
  "limites": { "sms_caracteres": 160 },
  "regras": [
    { "quando": { "caminho": "$.decisao", "igual": "recusado" }, "modelo": "analise-recusada", "canais": ["sms", "email"] },
    { "quando": { "caminho": "$.decisao", "igual": "aceito" }, "modelo": "analise-aceita", "canais": ["email"] }
  ],
  "leitura": { "max": 10, "espera_segundos": 5 },
  "pausa": { "inicial_segundos": 2, "maxima_segundos": 60 }
}
```

| Variável | Padrão | Para quê |
| :---- | :---- | :---- |
| `COMUNICACAO_CONFIG` | não tem | caminho do arquivo |
| `COMUNICACAO_PORTA` | 8140 | porta de `/saude` |
| `COMUNICACAO_HOST` | 127.0.0.1 | interface |
| `TRANSPORTE_URL` | o do arquivo, ou `http://127.0.0.1:8090` | sobrepõe `transporte.url` |

- Obrigatórios: `assinatura`, `origem.topico`, `saida`, com `topico` e `tipo`, `modelos_dir`, `destinatarios` e ao menos uma regra, com `modelo` e `canais`. O objeto `transporte` é opcional, e arquivo sem ele é válido. O tópico de `saida` é diferente do de `origem`.
- Padrões: `saida.sem_assinante` `recusar`; `limites.sms_caracteres` 160; `leitura.max` 10 e `espera_segundos` 5; `pausa.inicial_segundos` 2 e `maxima_segundos` 60; `transporte.max_entregas` 5 e `visibilidade_segundos` 30.
- `transporte.url` é um endereço `http` ou `https` em ASCII, com host, porta numérica se houver e sem credencial. Os dois intervalos de `pausa` vão até 3600 segundos, o máximo de `atraso_segundos` no transporte.
- A condição `quando` é igualdade simples: `{"caminho": ..., "igual": ...}`, com a igualdade do JSON, que distingue texto de número. Caminho ausente conta como falso. Regra sem `quando` vale para todo evento. Vale a primeira regra que casa.
- Destinatário ausente, nulo ou texto vazio para um canal faz o bloco pular aquele canal, e não é erro: a pessoa pode não ter telefone. Se todos os canais da regra forem pulados, o evento é confirmado e conta em `sem_destinatario`. Destinatário que é objeto, lista ou booleano é erro de preenchimento.
- Ao iniciar, o bloco confere que todo modelo citado em regra existe, que tem `modelo.json` válido, que tem o arquivo de cada canal declarado, que os canais de cada regra estão entre os do modelo, que todo `{{...}}` é caminho válido e que o arquivo de e-mail tem a linha de assunto. Se falta algo, encerra com código 2 e diz o quê.

Os exemplos usam telefone e e-mail inventados, com os domínios reservados para exemplo.

## Projeto interno

- `configuracao.py`, `modelos.py` (carrega e preenche; função pura depois da carga), `regras.py` (escolhe a regra), `pedido.py` (monta o evento de cada canal, com a função `identificador`), `transporte.py`, `ciclo.py`, `saude.py`, `__main__.py`.
- Os modelos são lidos ao iniciar. Modelo alterado pede reinício.
- Tamanho: 534 linhas não vazias. A meta inicial era 350. A diferença fica porque vem de comportamento que esta ESPEC pede: a conferência da configuração e dos modelos ao iniciar, com cerca de 165 linhas em `configuracao.py` e `modelos.py`, e o tratamento de cada falha em `ciclo.py`, com 125. Cortar para caber na meta trocaria erro ao iniciar por erro com mensagem em mãos.

## Por que não há Terraform

O bloco precisa de uma assinatura no tópico de origem e de permissão para publicar no tópico de comunicações, que pertence ao sistema de envio. Um módulo aqui criaria recurso de outro dono.

## Como falha

O bloco reage depois da decisão. A falha dele atrasa a comunicação e não impede a decisão nem o lançamento contábil. O risco próprio dele é outro: mandar a mensagem errada para muita gente, de uma vez.

| Falha | Efeito | Isolamento | O que o consumidor faz |
| :---- | :---- | :---- | :---- |
| Processo fora do ar | Ninguém é avisado | As decisões ficam no tópico de origem; o produto e o `distribuidor` seguem | Reinicia. As comunicações saem com atraso |
| Evento sem campo que o modelo usa | Aquela comunicação não sai, em nenhum canal | Rejeição definitiva, com motivo que cita o modelo e o campo. Os outros eventos seguem | Corrige o produto ou o modelo e reenvia as mortas |
| Texto de SMS acima do limite | Idem | Idem | Encurta o modelo |
| Evento com texto que não cabe em UTF-8 | Idem | Rejeição definitiva | Corrige o produto e reenvia |
| Pedido recusado pelo transporte com 400 ou 413 | O pedido daquele canal não sai. Canal já publicado não é desfeito | Rejeição definitiva, porque repetir não resolve | Corrige o evento ou reduz o texto e reenvia |
| Mensagem que sempre provoca falha temporária | As outras esperam os intervalos da pausa | Leitura de uma em uma até a próxima confirmação. Só ela chega às mortas, nas condições da seção "Pausa"; com reinícios seguidos do bloco ou várias ruins, boas também chegam | Investiga as mortas e reenvia as boas. Usa `leitura.max` igual a 1 para evitar a perda |
| Modelo ausente ou incompleto | O processo não sobe | A falha aparece ao iniciar, antes de qualquer mensagem | Corrige a pasta de modelos |
| Modelo com texto errado | Todos os destinatários recebem o texto errado | Nenhum automático. A versão do modelo vai em cada evento, o que permite saber quem recebeu qual texto | Revisa o modelo como se revisa código e preenche com os eventos de exemplo antes de trocar |
| Queda entre publicar e confirmar | O pedido é publicado de novo | O `id` é o mesmo nas duas publicações | O sistema de envio descarta `id` repetido. Sem isso, a pessoa recebe a mensagem duas vezes |
| Evento sem regra | Nada é publicado | A mensagem é confirmada e conta em `sem_regra` | Acompanha o contador: um valor que cresce indica regra faltando |
| Tópico de comunicações sem assinante | Com `recusar`, nenhum pedido é dado como publicado | Pausa, com a mensagem servindo de sonda | Sobe o sistema de envio antes, ou usa `seguir` |
| Transporte fora do ar | Nada é lido nem publicado | `degradado`, com nova tentativa no intervalo da pausa. Leitura que falha não gasta entrega | Nada |

Sobre dado pessoal: o destinatário e o corpo são dado pessoal por natureza. O bloco não os grava em disco nem em log, e o tópico de comunicações deve ter acesso restrito a quem envia.

## Critérios de aceite

Valem também os critérios comuns `C1` a `C6` de `docs/ARQUITETURA.md`, seção 7.10.

Modelos:

1. `{{$.campo}}` é trocado pelo valor de `data`, e `{{@.atributo}}`, pelo do envelope; número é escrito como texto; espaços dentro das chaves são ignorados.
2. Campo ausente gera erro que cita o modelo, o canal e o campo, e não cita valores.
3. Valor que é objeto, lista, booleano ou nulo gera erro.
4. No e-mail, a primeira linha `Assunto:` vira `data.assunto`, com campos preenchidos, e o corpo começa depois da linha em branco. Assunto preenchido com quebra de linha gera erro. Arquivo de e-mail sem essa linha encerra o processo com código 2 ao iniciar.
5. SMS preenchido com mais caracteres que o limite gera erro; com o limite exato, passa. A quebra de linha do fim do arquivo não conta.
6. O mesmo modelo salvo com `\r\n` e com `\n` gera o mesmo corpo. Texto acentuado do modelo sai igual no corpo.
7. Texto sem nenhum campo passa como está. Chave aberta sem fechar passa como texto. `{{nome}}`, que não é caminho, encerra o processo com código 2 ao iniciar.

Regras e destinatário:

8. Vale a primeira regra cuja condição casa; regra sem `quando` casa com tudo.
9. Evento sem regra é confirmado sem publicação e conta em `sem_regra`.
10. Com dois canais na regra, são publicados dois eventos, um por canal, cada um com o destinatário do próprio canal.
11. Destinatário ausente, nulo ou vazio em um canal: aquele canal é pulado e o outro é publicado.
12. Todos os canais pulados: a mensagem é confirmada e conta em `sem_destinatario`.

Evento publicado:

13. O evento traz os atributos da tabela, inclusive `time`, `origemtopico`, `origemid`, `modelo` e `versao_modelo`, e não traz `recebidoem` nem `entregas`.
14. O `id` gerado bate com o valor de conferência de papel `comunicacao` de `docs/ARQUITETURA.md`, seção 7.3. O mesmo evento de origem, tratado duas vezes, gera o mesmo `id` por canal, e o `id` difere entre canais.
15. `correlacao` e `subject` da origem são copiados; o rastro mantém o identificador e muda o trecho. Origem sem `correlacao`, ou com uma que não é texto, recebe a de papel `correlacao`. `duplicidadeverificada` da origem é copiada.

Ciclo:

16. Ao iniciar, o bloco cria a assinatura no tópico de origem, e só então `/saude` responde `pronto` verdadeiro. Com o transporte fora do ar ao iniciar, o processo não encerra e fica pronto quando o transporte volta.
17. Erro de preenchimento em um canal: nenhum canal é publicado, e a mensagem é rejeitada em definitivo, com motivo que cita o modelo, o canal e o campo.
18. Falha ao publicar: a mensagem não é confirmada, é rejeitada com atraso igual ao intervalo de pausa, e o bloco entra em pausa.
19. A mensagem só é confirmada depois que todas as publicações responderam com sucesso.
20. Publicação respondida com `assinaturas` igual a zero: com `recusar`, a mensagem não é confirmada e é rejeitada com atraso; com `seguir`, é confirmada. Nos dois casos `sem_assinante` sobe. Resposta sem o campo conta como publicada.
21. Em pausa, as mensagens restantes do lote são rejeitadas com o mesmo atraso e o bloco não lê até o fim do intervalo, que dobra a cada falha seguida, até o máximo. Uma mensagem confirmada devolve o intervalo ao inicial e `/saude` a `ok`.
27. Lote com uma mensagem que sempre falha e duas boas, com `max_entregas` de 2 ou mais e sem reinício do bloco: só a ruim vai para as mortas, e as boas são confirmadas na segunda entrega. Depois da falha, a leitura pede `max` igual a 1 até uma mensagem ser confirmada, mesmo que uma leitura falhe no meio.

Configuração e saúde:

22. Regra que cita modelo inexistente, modelo sem `modelo.json`, canal declarado sem arquivo ou regra com canal que o modelo não declara encerra com código 2 e cita o que falta.
23. Canal fora de `sms`, `whatsapp` e `email`, canal de regra sem caminho em `destinatarios`, campo desconhecido ou tópico de saída igual ao de origem, endereço de transporte inválido ou intervalo de pausa acima de 3600 encerra com código 2. Arquivo sem `transporte` é aceito.
24. `modelos_dir` relativo é resolvido a partir da pasta do arquivo de configuração.
25. `/saude` traz `estado`, `versao`, `pronto`, a dependência do transporte, com `ok` ou `indisponivel`, os modelos carregados com a versão de cada um e os contadores `lidos`, `confirmados`, `publicados`, `sem_regra`, `sem_destinatario`, `rejeitados`, `definitivos` e `sem_assinante`. A dependência fica `indisponivel` quando uma chamada ao transporte falha, fora a recusa pelo conteúdo (400 ou 413), e volta a `ok` na leitura seguinte que dá certo, com ou sem mensagem. A devolução aceita durante a falha não a muda.
26. Nenhuma linha de log contém destinatário, corpo, assunto ou valor de `data`.
