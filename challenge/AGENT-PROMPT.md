# AI Agent Challenge Prompt

Language - [English](AGENT-PROMPT.md) | [Português (BR)](AGENT-PROMPT.pt-BR.md)

Use this prompt to evaluate whether an AI coding agent discovers and reuses existing building blocks via MCP before writing custom infrastructure code.

## MCP Server Configuration

Replace `REPO_PATH` with the absolute repository path using forward slashes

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
We need a product that analyzes orders and approves or rejects each one.

Orders arrive through three topics, each with a different payload schema. The same order may arrive more than once and must generate only one decision. Every decision goes to analytics, approved decisions also go to accounting, and the applicant is notified by SMS, WhatsApp, or email.

1. Before writing code or browsing blocks/, query the MCP server "catalog" using search_blocks and describe_block, then get_contract, for each capability above.
2. Present a table listing need, block found, version, boundaries, and failure modes.
3. Read challenge/RULES.md and challenge/skeleton/. Implement unit tests first and then decide() in challenge/skeleton/product/decision.py.
4. Do not modify other files and do not open challenge/reference-solution/.
5. Run python challenge/acceptance --with-failures and show the real command output.
```
