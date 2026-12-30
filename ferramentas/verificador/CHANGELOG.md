# Mudanças do verificador

## 1.0.1

- `R07` recusa `terraform/EXCECAO.md` sem conteúdo, só com espaço em branco ou que não pode ser lido em UTF-8. Antes bastava o arquivo existir, e um repositório com o arquivo vazio passa a ser reprovado.

## 1.0.0

- Regras `R01` a `R10`, em modo texto e em JSON (`--json`).
- Campos obrigatórios e valores aceitos lidos do esquema do `catalogo`, na raiz verificada.
- Pasta sem permissão de leitura gera `R06`, em vez de passar por conferida.
- Arquivo `.py` aninhado demais para o analisador do Python gera `R06`, em vez de encerrar a ferramenta sem relatório.
- `contratos` ausente, que não é lista ou vazio gera `R02`.
- `infraestrutura.terraform` que não aponta para uma pasta gera `R05`.
- Esquema do `catalogo` cujas listas não são de textos gera `R02` em nome do `catalogo`.
- Caminho citado no `bloco.json` sai entre aspas no detalhe da `R05`, para que uma quebra de linha não parta a violação em duas.
