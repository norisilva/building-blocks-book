# ADR-003 Blueprint Hexagonal e Design Patterns

Idioma - [English](../../en/adrs/003-hexagonal-blueprint.md) | [Português (BR)](003-hexagonal-blueprint.md)

## Status

Aceito

## Contexto

A versão 1 manteve os blocos independentes entre si, mas a estrutura interna divergiu fortemente entre os blocos. Dependências eram instanciadas dentro de ciclos de execução, rotas HTTP misturavam transporte e validação de domínio e o estado de resiliência dependia de flags booleanas espalhadas.

## Decisão

Todo building block adota uma Arquitetura Hexagonal interna padronizada com fronteiras verificadas via AST

- `domain/` concentra entidades puras, objetos de valor, erros, especificações e serviços de domínio.
- `ports/` define interfaces tipadas `Protocol` para contratos de entrada e saída.
- `application/` orquestra casos de uso, workers de eventos e máquinas de estados usando apenas `domain/` e `ports/`.
- `adapters/` implementa servidores HTTP e MCP de entrada e adaptadores SQLite, HTTP e AWS opcionais de saída.
- `config/` trata carregamento e validação de configuração orientada a esquema.
- `bootstrap.py` atua como Composition Root único usando Factory para montar adaptadores concretos.

Os design patterns aplicados de modo consistente incluem Repository, Strategy, Specification, Builder, Chain of Responsibility, State Machine, Adapter e Factory.

## Consequências

- Todos os blocos apresentam a mesma estrutura cognitiva para desenvolvedores e agentes.
- Adaptadores de nuvem como DynamoDB e SQS/SNS conectam-se exatamente nas mesmas portas usadas por SQLite e transporte HTTP local sem tocar no domínio.
- O `tools/verifier` valida o isolamento de camadas através da regra `R11`.
