# ESPEC: verificador

Ferramenta de desenvolvimento. Não é building block.

Leia antes: `docs/ARQUITETURA.md`, seções 7.1, 7.2 e 7.8.

## O que faz

Lê as pastas de `blocos/` e confere, sem executar nada, se cada bloco obedece às convenções de `docs/ARQUITETURA.md`. É o guarda determinístico do repositório: transforma em verificação o que o ADR-01 do livro exige e que uma revisão humana deixaria passar.

## O que não faz

- Não roda os testes dos blocos. Isso é do `testar.py`.
- Não valida contrato OpenAPI ou AsyncAPI contra a especificação: confere só que o arquivo existe e é JSON.
- Não corrige nada.
- Não avalia qualidade de código.
- Não olha `ferramentas/` nem `desafio/`. A fronteira do produto do desafio tem teste próprio, em `desafio/testes/test_fronteira.py`.

## Contrato

Linha de comando, a partir de `ferramentas/verificador`:

```
python -m verificador [--raiz <pasta do repositorio>] [--json]
```

- Sem `--raiz`, usa a pasta duas acima da ferramenta.
- Sai com 0 se não há violação, 1 se há e 2 se a raiz não existe.
- Sem `--json`, escreve uma linha por violação: `<bloco>: <regra>: <detalhe>`.
- Com `--json`, escreve um relatório no formato de `contrato/relatorio.schema.json`.

## Regras verificadas

| Código | Regra |
| :---- | :---- |
| `R01` | A pasta tem `bloco.json`, `ESPEC.md`, `README.md`, `CHANGELOG.md`, `contrato/`, `testes/` com `__init__.py` e o pacote `<nome>/` com `__init__.py` e `__main__.py`. |
| `R02` | `bloco.json` é JSON, traz os campos obrigatórios do esquema e usa valores aceitos em `forma`, `estado` e `contratos[].tipo`. `contratos` é uma lista com ao menos um contrato. |
| `R03` | `nome`, no descritor, é igual ao nome da pasta e ao nome do pacote Python. |
| `R04` | `versao` é uma versão semântica. |
| `R05` | Todo caminho citado no descritor, em `contratos`, `configuracao.esquema` e `infraestrutura.terraform`, existe e fica dentro da pasta do bloco; `infraestrutura.terraform` aponta para uma pasta; todo arquivo de contrato é JSON; os nomes em `contratos` não se repetem. |
| `R06` | Nenhum arquivo `.py` do bloco importa módulo fora do conjunto permitido para o lugar onde está. |
| `R07` | Se há pasta `terraform/`, há `terraform/EXCECAO.md`, legível em UTF-8 e com algum texto além de espaço em branco, e `portabilidade.excecao` está preenchida com `provedor`, `motivo` e `custo_de_saida`. Se não há, `infraestrutura.terraform` é nulo. |
| `R08` | `como_falha` traz `modos`, `isolamento` e `consumidor_faz`, nenhum vazio. |
| `R09` | Nome de arquivo e de pasta do bloco não tem acento nem espaço. |
| `R10` | Todo bloco citado em `usa` existe em `blocos/`. |

### A regra `R06`

É a que cobra o "sem acoplamento de código em tempo de compilação". O conjunto permitido depende de onde o arquivo está:

| Onde está o arquivo `.py` | Pode importar |
| :---- | :---- |
| no pacote do bloco, `blocos/<nome>/<nome>/` | a biblioteca padrão e o próprio pacote `<nome>` |
| em `blocos/<nome>/testes/` | a biblioteca padrão, o pacote `<nome>` e o pacote `testes` da mesma pasta |
| em qualquer outro lugar da pasta do bloco, como `exemplos/` | a biblioteca padrão e o pacote `<nome>` |

- O pacote do bloco não pode importar `testes`. Um substituto de transporte ou de outro bloco mora em `testes/`, nunca no pacote de produção.
- `from testes.transporte_falso import X` e `import testes.apoio`, dentro de `testes/`, são permitidos. É assim que os blocos escrevem os substitutos pedidos por `docs/ARQUITETURA.md`, seção 7.8.
- Import relativo é permitido enquanto não sobe além do pacote em que o arquivo está.
- A lista de módulos da biblioteca padrão vem de `sys.stdlib_module_names`, e os imports são lidos com o módulo `ast`, sem executar o arquivo. O arquivo é lido com `encoding="utf-8-sig"`.
- Pastas `__pycache__`, `.terraform` e `dados-locais` não são percorridas.

### A regra `R02`

A lista de campos obrigatórios e os valores aceitos em `forma`, `estado` e `contratos[].tipo` não ficam no código da ferramenta. Ela os lê, a cada execução, de `blocos/catalogo/contrato/bloco.schema.json`, na raiz verificada: a lista `required` do primeiro nível e os `enum` desses três campos. É leitura de um arquivo de contrato, e não import de código, e garante que a ferramenta e o `catalogo` cobram a mesma coisa nesses pontos. Se o arquivo de esquema não existe, não é JSON ou não traz essas quatro listas de textos, a ferramenta acusa uma violação `R02` em nome do bloco `catalogo` e não aplica a `R02` aos demais.

`contratos` ausente, que não é lista ou vazio é sempre violação, mesmo que o esquema deixe de exigir o campo: sem contrato explícito não há building block (ADR-01).

A `R02` não valida o descritor inteiro contra o esquema. O tipo de `configuracao`, `infraestrutura` e `portabilidade`, por exemplo, não é conferido.

## Projeto interno

- Pacote `verificador`: `regras.py`, com uma função por regra, que recebe a pasta do bloco e devolve uma lista de violações, e `__main__.py`.
- Regra nova é função nova acrescentada a uma lista. Nenhuma regra conhece outra.
- Tamanho: 276 linhas não vazias de código de produção. A meta inicial era 250. A diferença fica porque cada regra é uma função própria; juntar regras para poupar linhas pioraria a leitura.

## Como falha

É ferramenta de linha de comando, sem estado e sem rede. Se um arquivo não pode ser lido, inclusive um `.py` com expressão aninhada demais para o analisador do Python, isso vira violação da regra que o lia, e as outras regras continuam. Import montado em tempo de execução, com `importlib` ou `__import__`, escapa da `R06`; a ferramenta declara esse limite no README.

## Critérios de aceite

Valem os critérios comuns `C5` e `C6` de `docs/ARQUITETURA.md`, seção 7.10. Os demais não se aplicam: a ferramenta não abre porta.

Todos os testes usam repositórios de exemplo montados pelo próprio teste em pasta temporária, com a própria cópia do arquivo de esquema. Nenhum teste lê as pastas reais de `blocos/`.

1. Num repositório de exemplo com um bloco correto, a saída é vazia e o código é 0.
2. Falta de qualquer arquivo ou pasta da `R01`, inclusive `testes/__init__.py`, gera uma violação que cita o que falta.
3. `bloco.json` malformado gera violação `R02`, e as demais regras que dependem dele não quebram a execução.
4. `forma` ou `estado` com valor fora da lista gera `R02`. Um campo acrescentado à lista `required` do arquivo de esquema passa a ser cobrado, sem mudança no código. `contratos` ausente, que não é lista ou vazio gera `R02`.
5. `nome` diferente do nome da pasta gera `R03`.
6. `versao` como `1.0` ou `v1.0.0` gera `R04`.
7. Caminho de contrato inexistente, contrato que não é JSON, dois contratos com o mesmo `nome` ou `infraestrutura.terraform` que não é pasta geram `R05`.
8. No pacote do bloco, `import requests`, `from outro_bloco import x`, `import outro_bloco.modulo` e `import testes` geram `R06`, com arquivo e linha; `import json` e import do próprio pacote não geram.
9. Em `testes/`, `from testes.transporte_falso import X`, `import testes.apoio`, import do pacote do bloco e `import unittest` não geram `R06`; `import requests` e `from outro_bloco import x` geram.
10. Import relativo que sobe além do pacote do bloco gera `R06`.
11. Pasta `terraform/` sem `EXCECAO.md`, com ele vazio, só com espaço em branco ou ilegível, ou com `portabilidade.excecao` nula, gera `R07`.
12. `como_falha` com campo vazio gera `R08`.
13. Arquivo com acento ou espaço no nome gera `R09`.
14. `usa` com bloco inexistente gera `R10`.
15. Com `--json`, a saída é um JSON com `violacoes`, `blocos_verificados` e `aprovado`, e o código de saída é o mesmo do modo texto.
16. `--raiz` apontando para pasta inexistente sai com 2.
17. Arquivo `.py` e `bloco.json` com texto acentuado, com e sem marca de ordem de bytes, são lidos sem erro.
18. Arquivo `.py` com expressão aninhada demais gera `R06` com o caminho, e as outras regras e os outros arquivos continuam a ser conferidos.

Conferência de integração, fora dos testes da pasta: rodado na raiz deste repositório, depois de os cinco blocos existirem, sai com 0. Quem confere é quem implementa `desafio/`, e o resultado vai para o README da raiz.
