# Especificação - Bloco Catalog v2.0.0

Idioma - [English](SPEC.md) | [Português (BR)](SPEC.pt-BR.md)

## Escopo Funcional

- Carregar e validar descritores `block.json` em uma ou mais pastas raiz.
- Buscar blocos por palavras-chave em inglês ou português via `GET /v1/blocks` e MCP `search_blocks`.
- Retornar descritores completos localizados via `GET /v1/blocks/{name}` e MCP `describe_block`.
- Retornar contratos JSON declarados via `GET /v1/blocks/{name}/contracts/{contract}` e MCP `get_contract`.

## Garantias de Interface

- As rotas, os parâmetros, os status, os cabeçalhos e os corpos do HTTP são os declarados em `contracts/openapi.json`. Um teste de contrato exercita o servidor real contra esse arquivo.
- Os idiomas suportados são `en` e `pt-BR`. Um idioma não suportado é erro, 422 no HTTP e erro de ferramenta no MCP, e nunca uma troca silenciosa para o inglês.
- A busca ignora maiúsculas e acentos, de modo que `catalogo` e `catálogo` retornam os mesmos blocos.
- O MCP roda apenas em stdio. A superfície fora do padrão está declarada em `extensions` no `contracts/mcp.json`.

## Comportamento em Falha

- Um descritor ou contrato que não é UTF-8, não é JSON estrito, tem aninhamento profundo demais ou formato errado é recusado sozinho. Os outros descritores continuam sendo servidos, e o recusado aparece em `rejected` no `/health`.
- Sem nenhum descritor válido, `/health` responde 503 e as rotas de busca respondem uma lista vazia.
- Um erro de configuração ou uma raiz inexistente na inicialização encerra o processo com código de saída 2.
- No modo HTTP, o servidor para de forma limpa no SIGTERM, no Ctrl+C e, no Windows, no Ctrl+Break: deixa de aceitar conexões, fecha o socket de escuta e sai com código 0. Um pedido que estava sendo respondido nesse instante não é drenado. O modo MCP termina quando o stdin fecha.

## Limites Operacionais

- O catálogo é um plano de descoberta somente de leitura. Não é um registro de tempo de execução e não guarda estado além da cópia em memória.
- Com `reload.mode = "startup"`, um descritor alterado só fica visível depois de um reinício. Com `ttl`, fica visível em no máximo `reload.ttl_seconds`.
- Todo descritor é validado contra `contracts/block.schema.json` na carga, a cada recarga. O que fere o esquema é recusado sozinho, e o motivo em `/health` cita até três dos campos com problema. O validador cobre apenas as palavras-chave que esse esquema usa.
- A biblioteca padrão reduz uma barra dupla inicial antes do roteamento, de modo que `//health` responde como `/health`.
