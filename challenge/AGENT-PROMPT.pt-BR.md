# Prompt do Desafio para Agente de IA

Idioma - [English](AGENT-PROMPT.md) | [Português (BR)](AGENT-PROMPT.pt-BR.md)

Utilize este prompt para avaliar se um agente de IA consulta e reutiliza os building blocks disponíveis via MCP antes de escrever código de infraestrutura próprio.

## Configuração do Servidor MCP

Substitua `REPO_PATH` pelo caminho absoluto do repositório usando barras normais

```json
{
  "mcpServers": {
    "catalog": {
      "command": "python",
      "args": ["-m", "catalog", "mcp"],
      "env": { "PYTHONPATH": "REPO_PATH/blocks/catalog" }
    }
  }
}
```

## Prompt

```text
Precisamos de um produto que faça a análise de pedidos e aprove ou recuse cada um.

Os pedidos chegam por três tópicos com formatos diferentes. O mesmo pedido pode chegar mais de uma vez e deve gerar uma única decisão. Toda decisão vai para o analítico, pedidos aprovados também vão para a contabilidade e a pessoa interessada é avisada por SMS, WhatsApp ou email.

1. Antes de escrever código ou abrir blocks/, consulte o servidor MCP "catalog" usando search_blocks e describe_block com locale pt-BR e depois get_contract, que não recebe locale, para cada necessidade acima.
2. Mostre uma tabela com necessidade, bloco encontrado, versão, fronteiras e modos de falha.
3. Leia challenge/RULES.pt-BR.md e challenge/skeleton/. Escreva os testes unitários primeiro e depois a função decide em challenge/skeleton/product/decision.py.
4. Não altere outros arquivos e não abra challenge/reference-solution/.
5. Execute python challenge/acceptance --with-failures e apresente a saída real do comando.
```
