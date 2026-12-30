# Histórico

## 0.1.2

- O prazo do recibo conta da chegada da mensagem, e não do começo da espera.
- Falha ao levar uma mensagem esgotada para as mortas não derruba a leitura nem gasta entrega das outras do lote.
- Assinatura que falha pela metade responde `404` na leitura e `201` no `PUT` seguinte.

## 0.1.1

- Mensagem lida para quem já saiu volta para a fila na hora, e não no fim do prazo.
- Rejeição definitiva repetida depois de falha aparece uma vez só nas mortas e é reenviada uma vez só.
- Falha ao devolver as outras mortas não transforma em erro um reenvio já feito.
- Testes de falha do provedor e de equivalência com o `transporte-local`.

## 0.1.0

- Primeira versão: assinatura, publicação, leitura com espera, confirmação, rejeição com atraso e definitiva, mensagens mortas com reenvio, `/v1/topicos` e `/saude`.
- Recusa de endereço que não seja o da própria máquina, na configuração e em cada pedido.
