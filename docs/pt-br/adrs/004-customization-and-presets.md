# ADR-004 Níveis de Personalização e Presets de Golden Path

Idioma - [English](../../en/adrs/004-customization-and-presets.md) | [Português (BR)](004-customization-and-presets.md)

## Status

Aceito

## Contexto

A versão 1 apresentava flexibilidade mínima de configuração. Módulos Terraform expunham entre duas e cinco variáveis, canais de comunicação estavam fixos em três valores, regras suportavam apenas igualdade simples e os blocos de idempotência e catálogo não possuíam arquivo de configuração.

## Decisão

Todos os building blocks seguem o princípio Opinativo por Padrão e Extensível por Design

- A personalização em nível de aplicação oferece defaults seguros de Golden Path somados a configuração declarativa rica com pipelines de transformação de campos, regras compostas via Specification, canais dinâmicos de comunicação, chaves de idempotência configuráveis e backends plugáveis de armazenamento e transporte.
- Módulos Terraform em `idempotency`, `ingestion`, `distributor` e `communication` disponibilizam presets `profile` com `dev`, `standard` e `production` combinados com sobrescrita granular de criptografia, retenção, capacidade, filtros, políticas IAM, DLQs, tags e alarmes.
- Uma CLI unificada de plataforma `python -m bb` codifica os Golden Paths de Consumidor e de Produtor.

## Consequências

- Consumidores começam em minutos com configuração mínima e escalam para requisitos de produção sem bifurcar o código fonte dos blocos.
