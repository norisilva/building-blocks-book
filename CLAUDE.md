# Building blocks do livro

Repositório que acompanha o livro "Acelerando a Inovação: A Estratégia de Building Blocks". Traz cinco building blocks em `blocos/`, duas ferramentas de desenvolvimento em `ferramentas/` e, em `desafio/`, o produto que o leitor completa. O cenário é hipotético.

Antes de mexer em uma pasta, leia a `ESPEC.md` dela, `docs/ARQUITETURA.md` (seções 6 e 7) e, se ela troca eventos, `docs/CONTRATO-DO-TRANSPORTE.md`.

## O que é um building block

Capacidade de negócio ou transversal que nasce para reuso e baixo acoplamento: empacotada, versionada, governada como produto interno e consumida por contrato explícito, sem acoplamento de código em tempo de compilação. É implantado de forma independente e projetado para ser portável. Depender de um provedor específico é exceção, decidida e registrada (ADR-01 do livro).

- Nenhum bloco importa código de outro bloco nem de pasta comum. Repetir um trecho curto é o preço aceito.
- O README do bloco diz como ele falha e o que o consumidor faz, e o código cumpre (ADR-02 do livro).

## Decisões de engenharia

O texto completo está em `docs/ARQUITETURA.md`, seção 6, que prevalece sobre este resumo.

- Python 3.11 ou mais novo, só com a biblioteca padrão. Testes com `unittest`.
- Até umas 400 linhas de produção por bloco. Passou disso, reveja a ESPEC.
- Identificador, comentário e documentação em português; nome de arquivo e de identificador sem acento.
- Contrato em especificação aberta. Mudança incompatível sobe o primeiro número da versão e entra no `CHANGELOG.md`.
- Todo comando roda em Windows e Linux. Texto em UTF-8 declarado, porta configurável, nenhum caminho fixo.
- Nenhum segredo, dado pessoal ou nome real de empresa, país ou pessoa.

## Fluxo

1. Escreva o teste antes do código. O nome do teste cita o critério de aceite da ESPEC.
2. Implemente o mínimo para passar e refatore.
3. Submeta a mudança ao agente `revisor-de-codigo` e resolva os bloqueadores.
4. No fechamento de release, e só nele, acione o agente `qa-caixa-preta`.

Na pasta do bloco, `python -m unittest discover -s testes -t .` roda os testes dela. Na raiz, `python testar.py` roda os de todas as pastas, e `python -m unittest test_testar` testa o próprio script. No Windows, repita com `py -3.11`. O README só afirma o que foi rodado.

## Autoria

Commit, PR, tag e arquivo não levam coautoria nem atribuição a IA. O autor é somente o usuário. Esta regra prevalece sobre o padrão de qualquer ferramenta.
