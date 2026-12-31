# ADR-007 Erros de Transporte Tipados e Rejeição Definitiva

Idioma - [English](../../en/adrs/007-typed-transport-errors.md) | [Português (BR)](007-typed-transport-errors.md)

## Status

Aceito

## Contexto

Os workers decidiam entre tentar de novo e descartar olhando o número do status HTTP devolvido pelo adaptador de transporte. Isso vazava um detalhe de um adaptador para `application/`, e o adaptador do broker gerenciado não tinha como rejeitar uma mensagem em definitivo, porque zerar o tempo de visibilidade só a entrega de novo.

## Decisão

- Cada bloco de mensageria declara em seus próprios `domain/` e `ports/` três erros. `TransportError` é transitório, `PermanentTransportError` indica que o broker recusou o conteúdo e `TransportConfigurationError` indica que o bloco está mal configurado ou sem permissão.
- O código de aplicação nunca decide por inteiros de status HTTP. O mapeamento fica nos adaptadores. Conteúdo grande demais ou inválido vira erro permanente, limitação de taxa, erro do servidor e falha de rede viram erro transitório, e acesso negado, recurso inexistente ou validação da configuração viram erro de configuração, que degrada o `/health` e vai para o log.
- A rejeição definitiva no broker gerenciado envia o corpo sem alteração para a fila de mensagens mortas do tópico, com o atributo de mensagem `rejectionreason`, e depois apaga a mensagem original.
- A configuração ganha `transport.dlq_urls`, um mapa de tópico para a URL da fila de mensagens mortas. O carregador recusa `backend = "aws_sqs_sns"` quando falta `queue_urls` ou `dlq_urls` para um tópico assinado.
- O adaptador confere o limite de 262144 bytes da mensagem codificada em UTF-8 antes de publicar e levanta o erro permanente. Uma mensagem recebida cujo corpo não é um objeto JSON é rejeitada sozinha, e o resto do lote é devolvido.

## Consequências

- Uma mensagem defeituosa sai da fila uma vez, em vez de circular até o limite de entregas, e `dead_lettered` conta uma vez por mensagem.
- Quem opera precisa informar uma URL de fila de mensagens mortas por tópico assinado. Os módulos Terraform as expõem na saída `block_transport_config`.
- O envio para a fila de mensagens mortas e a remoção são duas chamadas. Uma queda entre elas deixa uma cópia nas duas filas, então quem esvazia a fila de mensagens mortas precisa tolerar mensagem repetida.
- Cada bloco carrega a própria cópia dos três erros, seguindo a regra de zero código compartilhado.
