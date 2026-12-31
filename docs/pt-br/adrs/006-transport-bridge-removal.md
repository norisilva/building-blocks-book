# ADR-006 Remoção da Ponte de Transporte

Idioma - [English](../../en/adrs/006-transport-bridge-removal.md) | [Português (BR)](006-transport-bridge-removal.md)

## Status

Aceito

## Contexto

A versão 1 trazia uma ferramenta de ponte de transporte. Era um processo à parte que servia o mesmo contrato HTTP de transporte do `tools/local-transport` sobre os tópicos e as filas de um emulador local de nuvem. Os blocos só falavam o contrato HTTP, a ponte criava os próprios recursos em vez de usar os declarados nos módulos Terraform e era a única peça que exigia um pacote de terceiros.

## Decisão

- A ponte de transporte sai na versão 2 e não é substituída por outro processo.
- Cada bloco orientado a eventos fala com o broker gerenciado pelo próprio adaptador de saída `AwsSqsSnsTransport`, escolhido por `transport.backend = "aws_sqs_sns"` e alimentado com as filas, as filas de mensagens mortas e os tópicos criados pelo módulo Terraform do bloco.
- O `boto3` continua opcional, é importado somente dentro de `adapters/outbound/` e é declarado em `optional_dependencies` no descritor do bloco.
- O `tools/local-transport` continua sendo o único processo de transporte do modo local.

## Consequências

- Um salto e um processo deixam de existir no caminho de nuvem, e os recursos usados em execução são os que o módulo Terraform provisiona.
- O adaptador de nuvem fica repetido em três blocos de propósito, seguindo a regra de zero código compartilhado.
- O desafio ponta a ponta roda somente contra o `tools/local-transport`. Os adaptadores de nuvem são cobertos por testes com clientes falsos, e não por uma execução contra emulador, de modo que o comportamento que só um broker real mostra não é provado por este repositório.
- Quem dependia da ponte para apontar os blocos da versão 1 para um emulador precisa migrar para a configuração do adaptador.
