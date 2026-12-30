# Especificação da ponte-de-transporte

## O que faz

Cumpre o [contrato do transporte](../../docs/CONTRATO-DO-TRANSPORTE.md) sobre um tópico (SNS) e filas (SQS) do emulador. O contrato formal é o [OpenAPI do transporte-local](../transporte-local/contrato/openapi.json). Ele não é copiado aqui, para não haver duas versões.

## O que não faz

- Não fala com conta real. O endereço externo é recusado, e a credencial é fictícia e fixa.
- Não é building block: não tem descritor e não entra no catálogo.

## Como o contrato vira recurso

| Contrato | Provedor |
| :---- | :---- |
| tópico | um tópico, com nome `<prefixo>-<resumo>` |
| assinatura | uma fila `<prefixo>-<resumo>`, ligada ao tópico com entrega do corpo sem envelope |
| mensagens mortas | uma fila `<prefixo>-<resumo>-mortas` por assinatura |
| nome com ponto | o provedor não aceita ponto em fila nem em tópico; o nome do recurso é um resumo SHA-256, e o do contrato fica nas etiquetas da fila |
| `max_entregas` | etiqueta da fila; a ponte aplica o limite na leitura |
| `visibilidade_segundos` | prazo de visibilidade da fila |
| `posicao` | atributo da mensagem, gerado pela ponte a partir do relógio em microssegundos |
| `recibo` | texto da ponte, que aponta em memória para a entrega do provedor; vence `visibilidade_segundos` depois da chegada da mensagem à ponte |
| rejeição com atraso | mudança do prazo de visibilidade daquela entrega |
| rejeição definitiva | gravação na fila de mortas, com motivo, entregas e instante, e depois remoção |

A ponte não usa o desvio automático do provedor para as mortas: ele não registra o motivo, a contagem nem o instante que o contrato pede.

Limite conhecido: as esgotadas são enterradas em série, dentro da leitura, e esse tempo sai do prazo de visibilidade das boas do mesmo lote. Se o provedor demora a gravar, uma boa pode sair com o recibo vencido, repetida na mesma resposta, ou ir para as mortas sem que alguém a tenha recebido com recibo válido. A leitura com `max` igual a 1 não junta boa e esgotada. O código fica assim nesta versão, e nenhum teste da suíte cobre o caso. As condições medidas estão no [README](README.md), em "Esgotadas e boas na mesma leitura".

## Critérios de aceite

| Código | Critério | Teste |
| :---- | :---- | :---- |
| P1 | endereço externo encerra com código 2, sem precisar do emulador nem do `boto3` | `test_endereco.Endereco` |
| P2 | pedido para outro host é barrado no envio, e credencial, perfil e proxy do ambiente são ignorados | `test_endereco.Cliente`, `test_caminho` |
| P3 | assinar, publicar, ler, confirmar e rejeitar cumprem o contrato | `test_caminho` |
| P4 | a morta guarda posição, entregas, motivo e instante, e listar não a consome | `test_caminho` |
| P5 | sem o emulador, `/saude` responde 503 e as operações, 500 | `test_endereco.SemEmulador` |
| P6 | a ponte volta sozinha depois da queda do provedor, e erro dele não perde mensagem nem recibo | `test_falhas` |
| P7 | leitores e pontes diferentes dividem a assinatura sem repetir mensagem, dentro do prazo de visibilidade; fora dele vale a entrega de ao menos uma vez | `test_falhas` |
| P8 | a mesma sequência de chamadas tem o mesmo status e corpo no `transporte-local` e na ponte | `test_equivalencia` |
| P9 | o recibo vale o prazo de visibilidade contado da chegada da mensagem, mesmo quando ela chega no fim da espera | `test_falhas` |
| P10 | falha ao enterrar uma esgotada não perde as outras do lote, salvo o limite de tempo descrito acima, e assinatura pela metade não conta como criada | `test_falhas` |
| C1 a C4 | os comuns de `docs/ARQUITETURA.md`, 7.10 | `test_endereco` |
