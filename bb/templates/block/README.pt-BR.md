# Building Block __TITLE__

[English](README.md)

## Propósito e Fronteira

Este bloco foi gerado por `python -m bb scaffold` e ainda precisa receber a sua capacidade. Hoje ele cuida de uma coisa só: um processo que sobe, valida a configuração e responde a `GET /health`. Troque este parágrafo pelo que o bloco faz e, tão importante quanto, pelo que ele se recusa a fazer.

## Golden Path em 60 Segundos

```bash
cd blocks/__NAME__
python -m __NAME__ --config examples/minimal.config.json
python -m unittest discover -s tests -t .
```

O executor de testes do repositório (`python run_tests.py`) descobre sozinho cada pasta em `blocks/`, então este bloco já faz parte da execução completa.

## Níveis de Personalização

1. Padrões: rode sem arquivo; o bloco escuta em `127.0.0.1:8300`.
2. Arquivo: passe `--config` com um documento JSON que siga `contracts/config.schema.json`.
3. Ambiente: `__ENV___CONFIG`, `__ENV___HOST` e `__ENV___PORT` têm precedência sobre o arquivo.

## Modos de Falha e Recuperação

Uma configuração inválida encerra o processo com código de saída 2 e uma linha de log que nomeia o campo. Uma porta ocupada encerra com código 3. Enquanto o processo está fora, os consumidores recebem erro de conexão e decidem o que fazer conforme a própria tolerância.
