# Exceção de portabilidade

O modo local do bloco não depende de provedor. Este módulo depende, e a dependência fica registrada aqui.

| Campo | Registro |
| :---- | :---- |
| Provedor | AWS: filas do SQS, assinatura de tópicos do SNS e política do IAM |
| Motivo | Fila gerenciada com reentrega e mensagens mortas é serviço que quase nenhum time opera por conta própria. |
| Custo de saída | Um adaptador novo para as operações do contrato do transporte e um módulo novo. Não há dado a migrar além de esvaziar as filas. |

Hoje o custo não foi assumido: o adaptador que trocaria `ingestao/transporte.py` pelo broker não está escrito.
