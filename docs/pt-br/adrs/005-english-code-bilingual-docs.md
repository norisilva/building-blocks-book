# ADR-005 Código em Inglês e Documentação Bilíngue

Idioma - [English](../../en/adrs/005-english-code-bilingual-docs.md) | [Português (BR)](005-english-code-bilingual-docs.md)

## Status

Aceito

## Contexto

A versão 1 utilizava português em diretórios, identificadores de código, rotas HTTP, campos JSON e recursos Terraform, reduzindo o alcance internacional e divergindo do padrão da indústria.

## Decisão

- Todo código fonte, diretórios, contratos, rotas HTTP, atributos CloudEvents, variáveis de ambiente, logs estruturados, ferramentas MCP, testes e recursos Terraform passam a ser escritos em inglês.
- Toda documentação voltada a pessoas é mantida em paralelo em inglês e português do Brasil.
- Os descritores `block.json` armazenam metadados canônicos em inglês somados a seções `i18n.pt-BR` e palavras-chave bilíngues para que buscas em inglês ou português funcionem nativamente por HTTP e MCP.
- O `tools/verifier` confere paridade documental via regra `R12` e cobertura bilíngue do descritor via regra `R16`.

## Consequências

- Engenheiros internacionais podem adotar o repositório diretamente enquanto leitores do livro em português mantêm documentação e descoberta de primeira classe.
