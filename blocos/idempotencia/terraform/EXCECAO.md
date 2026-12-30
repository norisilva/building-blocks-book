# Exceção de portabilidade

O modo local do bloco não depende de provedor. Este módulo depende, e a dependência fica registrada aqui.

| Campo | Registro |
| :---- | :---- |
| Provedor | AWS: tabela do DynamoDB e política do IAM |
| Motivo | Expiração nativa e escrita condicional dispensam rotina de limpeza e servidor de banco. |
| Custo de saída | Reescrever a classe de armazenamento, atrás de uma interface de quatro operações. Sem migração de dados: as chaves expiram sozinhas. |

Para trocar sem migrar, os dois armazenamentos ficam em paralelo por um período igual à maior validade em uso. A `validade_segundos` aceita até 2592000, ou 30 dias, e esse é o pior caso.

Hoje o custo não foi assumido: a implementação de `idempotencia/armazem.py` para esta tabela não está escrita.
