# Mudanças do catalogo

## 1.0.0

Primeira versão.

- API HTTP de consulta: lista, busca, descritor, contrato e saúde.
- Servidor MCP por stdio, na revisão 2026-07-28, com compatibilidade com a 2025-11-25.
- `NaN`, infinito e número fora do alcance são recusados no descritor, no contrato e na linha do MCP.
- Endereço malformado responde 400, e falha interna, 500, em `application/problem+json`.
- `forma` vazia responde 422, como no MCP.
- `CATALOGO_HOST` vazia vale como o padrão, `127.0.0.1`.
