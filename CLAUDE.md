# Building Blocks Reference Repository v2.0.0

Repository accompanying the book Building Blocks com IA - a estratégia que não começa do zero. It provides five customizable building blocks in `blocks/`, platform tools in `tools/`, an orchestration layer in `runtime/`, Terraform modules checked by `terraform validate` and `terraform test`, and a product challenge in `challenge/`.

## Architectural Rules

1. Zero compile-time coupling between blocks. No block imports code from another block or from a shared library folder.
2. Standardized Hexagonal Architecture inside every block with strict layer boundaries `domain/`, `ports/`, `application/`, `adapters/`, `config/`, and `bootstrap.py`.
3. Opinionated Golden Path defaults combined with deep customization in configuration files, environment variables, and Terraform modules.
4. All code, identifiers, contracts, HTTP routes, CloudEvents fields, logs, tests, and Terraform resources are written in English.
5. All human-facing documentation is bilingual in English and Brazilian Portuguese.
6. Local mode uses Python 3.11+ standard library only. Cloud adapters such as `boto3` are strictly optional and isolated in outbound adapters.

## Core Commands

- `python -m bb verify` runs all 16 Architectural Fitness Functions. It is static analysis and does not run the blocks.
- `python run_tests.py` runs every discovered suite and prints the test count of each one. Run all commands from the repository root.
- `python -m bb up --decision challenge/reference-solution/decision.py` starts the full local stack.
- `python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures` runs end-to-end acceptance tests.
