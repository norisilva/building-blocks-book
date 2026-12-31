# Building Block Catalog

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

## Propósito e Fronteira

Indexa descritores de building blocks e expõe descoberta bilíngue e consulta de contratos abertos por HTTP e MCP stdio. Não atua como service mesh nem como proxy de plano de dados.

## Golden Path em 60 Segundos

```bash
cd blocks/catalog
python -m catalog
```

Consulte blocos em inglês ou português por HTTP

```bash
curl "http://127.0.0.1:8100/v1/blocks?query=deduplication"
curl "http://127.0.0.1:8100/v1/blocks?query=duplicidade&locale=pt-BR"
```

Inicie o servidor MCP para agentes de IA

```bash
python -m catalog mcp
```

## Níveis de Personalização

| Nível | Foco | Exemplos de Configuração |
| --- | --- | --- |
| Básico | Valores do Golden Path | Sem configuração obrigatória, busca ponderada por campo, indexação EN e PT-BR |
| Intermediário | Busca e recarga | `search.strategy`, `search.field_weights`, `search.extra_stopwords`, `reload.mode` |
| Avançado | Múltiplas raízes e cache MCP | `roots`, `mcp.cache_ttl_ms`, `mcp.cache_scope`, `mcp.default_locale` |

O arquivo de configuração é estrito. Uma chave desconhecida em qualquer nível, um valor de tipo errado ou um valor fora do limite encerra o processo com código de saída 2. Os limites estão em [contracts/config.schema.json](contracts/config.schema.json).

| Variável de ambiente | Efeito |
| --- | --- |
| `CATALOG_CONFIG` | Caminho do arquivo JSON de configuração |
| `CATALOG_ROOTS` | Pastas a varrer, separadas pelo separador de caminhos do sistema operacional. Substitui `roots` |
| `CATALOG_HOST` | Endereço de escuta. Substitui `http.host` |
| `CATALOG_PORT` | Porta de escuta de 0 a 65535. Substitui `http.port` |

## Regras do HTTP

- As rotas são exatas. Uma barra no fim ou duplicada responde 404.
- `/v1/blocks` aceita apenas `query`, `shape` e `locale`. `/health` não aceita parâmetro. As outras rotas aceitam apenas `locale`. Um parâmetro não declarado ou repetido responde 400.
- `locale` é `en` ou `pt-BR`. Qualquer outro valor, inclusive vazio, responde 422.
- HEAD responde como GET, sem o corpo. Qualquer outro método responde 405 com `Allow: GET, HEAD`.
- Todo erro é um documento RFC 9457 servido como `application/problem+json`, com um status por `type`.

## Regras do MCP

- Uma mensagem JSON-RPC por linha em stdio. `jsonrpc` precisa ser o texto `2.0`, e o id, um texto ou um inteiro.
- Uma linha que não pode ser interpretada, ou uma requisição sem id utilizável, recebe resposta com `id: null`. Notificações e respostas do cliente nunca recebem resposta.
- `initialize` responde com a versão de protocolo pedida quando o servidor a suporta, e com a revisão legada nos demais casos.
- Os esquemas de entrada das ferramentas são fechados. `get_contract` aceita `locale` e o ignora.
- Tudo o que fica fora da revisão legada do MCP está listado em `extensions` no [contracts/mcp.json](contracts/mcp.json).

## Quando Usar e Quando Sair do Golden Path

- Use como primeiro passo antes de implementar qualquer capacidade transversal nova.
- Não coloque chamadas ao catálogo no caminho crítico de processamento de requisições ou eventos.

## Contratos

- API OpenAPI - [contracts/openapi.json](contracts/openapi.json)
- Esquema de descritor - [contracts/block.schema.json](contracts/block.schema.json)
- Esquema de configuração - [contracts/config.schema.json](contracts/config.schema.json)
- Contrato MCP - [contracts/mcp.json](contracts/mcp.json)

## Modos de Falha e Recuperação

- Descritores `block.json` inválidos são recusados um a um e listados em `rejected` no `/health`, com estado `degraded`. Cada um é identificado pelo caminho relativo à pasta varrida, nunca por um caminho absoluto do servidor.
- Sem nenhum descritor válido, `/health` retorna 503 `unavailable` e mantém o formato do corpo de saúde.
- O processo encerra com código 2 na inicialização quando a configuração é inválida ou quando uma pasta de `roots` não existe. Uma pasta que desaparece depois apenas degrada o `/health`.
- O processo encerra com código 3 quando a porta de escuta está ocupada.

## Checklist de Prontidão para Produção

- Execute `python -m bb verify` no CI para garantir descritores válidos antes de publicar.
- Ative `reload.mode = "ttl"` quando os descritores forem atualizados dinamicamente em volumes montados.
