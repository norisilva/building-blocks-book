# ADR-001 Definição de Building Block

Idioma - [English](../../en/adrs/001-building-block-definition.md) | [Português (BR)](001-building-block-definition.md)

## Status

Aceito

## Contexto

Times frequentemente confundem building blocks com bibliotecas compartilhadas de código ou serviços monolíticos. Bibliotecas compartilhadas introduzem acoplamento em tempo de compilação e atualizações coordenadas entre consumidores.

## Decisão

Um building block neste repositório é uma capacidade de negócio ou transversal reutilizável que é

- Empacotada, versionada e governada como produto interno.
- Consumida exclusivamente por contratos abertos explícitos como OpenAPI, AsyncAPI, JSON Schema e MCP.
- Implantada de forma independente sem importação de código entre blocos em tempo de compilação.
- Portável por padrão no modo local, com qualquer dependência de provedor de nuvem registrada explicitamente em `terraform/PORTABILITY-EXCEPTION.md`.

## Consequências

- Cada bloco controla seu próprio processo, contratos, testes, descritor e módulo de infraestrutura.
- Pequena lógica utilitária repetida entre blocos é preferida em relação a uma biblioteca compartilhada.
- Mudanças que quebram contrato exigem incremento da versão principal semântica.
