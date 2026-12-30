# verificador

Lê as pastas de `blocos/` e confere, sem executar nada, se cada bloco obedece às convenções de `docs/ARQUITETURA.md`. A regra central é a `R06`: nenhum bloco importa código de outro bloco nem de pasta comum.

É ferramenta de desenvolvimento, e não building block. Não abre porta, não usa rede e não guarda estado.

## O que não faz

- Não roda os testes dos blocos. Isso é do `testar.py`, na raiz.
- Não valida OpenAPI nem AsyncAPI contra a especificação. Confere só que o arquivo existe e é JSON.
- Não corrige nada e não avalia qualidade de código.
- Não olha `ferramentas/` nem `desafio/`.
- **Não enxerga import montado em tempo de execução.** `importlib.import_module("outro_bloco")` e `__import__("outro_bloco")` escapam da `R06`, que lê só as instruções `import` e `from`. Um teste registra esse limite. São exemplos, e não a lista completa: `runpy.run_module("outro_bloco")` também escapa. Quem revisa o código precisa procurar carga de módulo por nome.
- **Não separa um bloco de um módulo da biblioteca padrão com o mesmo nome.** Se houver um bloco chamado `platform`, `import platform` em outro bloco passa na `R06`.
- **Não valida o `bloco.json` inteiro contra o esquema.** A `R02` cobra os campos obrigatórios, os valores de `forma`, `estado` e `contratos[].tipo` e ao menos um contrato. O tipo de `configuracao`, `infraestrutura` e `portabilidade`, por exemplo, não é conferido.
- **Segue a regra de caminhos do sistema em que roda.** No Windows, um caminho citado com barra invertida ou com maiúscula trocada passa na `R05`.

## Como rodar

A partir desta pasta, só com a biblioteca padrão:

```
python -m verificador
python -m verificador --raiz <pasta do repositorio> --json
```

Conferido na raiz deste repositório em 30 de dezembro de 2026, com Python 3.15.3 no Windows: `python -m verificador`, a partir desta pasta, não escreveu nenhuma violação e saiu com código 0. O comando não roda como `python ferramentas/verificador`: a pasta não tem `__main__.py`, que fica dentro do pacote.

## Como configurar

| Opção | Efeito | Padrão |
| :---- | :---- | :---- |
| `--raiz <pasta>` | repositório a verificar | a pasta duas acima desta |
| `--json` | escreve o relatório no formato de `contrato/relatorio.schema.json` | uma linha de texto por violação |

Não há variável de ambiente nem arquivo de configuração. A lista de campos obrigatórios e os valores aceitos em `forma`, `estado` e `contratos[].tipo` vêm de `blocos/catalogo/contrato/bloco.schema.json`, na raiz verificada. Mudou o esquema, mudou o que a `R02` cobra.

| Código de saída | Significado |
| :---- | :---- |
| 0 | nenhuma violação |
| 1 | há violação |
| 2 | a raiz não existe ou a opção é inválida |

## Regras

| Código | O que cobra |
| :---- | :---- |
| `R01` | arquivos e pastas obrigatórios do bloco |
| `R02` | `bloco.json` legível, com os campos e valores do esquema e ao menos um contrato |
| `R03` | `nome` igual ao da pasta |
| `R04` | `versao` semântica |
| `R05` | caminhos citados existem dentro da pasta, o de Terraform é uma pasta, contratos são JSON e têm nomes únicos |
| `R06` | imports só da biblioteca padrão e do próprio pacote; em `testes/`, também do pacote `testes` |
| `R07` | módulo Terraform com a exceção de portabilidade registrada: `EXCECAO.md` com conteúdo e campos preenchidos no `bloco.json`. A regra não julga o texto do arquivo |
| `R08` | `como_falha` preenchido |
| `R09` | nomes de arquivo e de pasta sem acento nem espaço |
| `R10` | todo bloco citado em `usa` existe |

O texto completo de cada uma está na `ESPEC.md`.

## Exemplo

Saídas reais, de um repositório de exemplo com dois blocos. O bloco `exemplo` tem `"versao": "1.0"` e importa código do `catalogo`.

```
$ python -m verificador --raiz repositorio-exemplo
exemplo: R04: versao não é semântica: '1.0'
exemplo: R06: exemplo/regra.py:2 importa catalogo
```

Código de saída: 1. O mesmo repositório, em JSON:

```
$ python -m verificador --raiz repositorio-exemplo --json
{
  "aprovado": false,
  "blocos_verificados": [
    "catalogo",
    "exemplo"
  ],
  "violacoes": [
    {
      "bloco": "exemplo",
      "regra": "R04",
      "detalhe": "versao não é semântica: '1.0'",
      "arquivo": "bloco.json"
    },
    {
      "bloco": "exemplo",
      "regra": "R06",
      "detalhe": "exemplo/regra.py:2 importa catalogo",
      "arquivo": "exemplo/regra.py",
      "linha": 2
    }
  ]
}
```

Depois de corrigir os dois pontos, com código de saída 0:

```
$ python -m verificador --raiz repositorio-exemplo --json
{
  "aprovado": true,
  "blocos_verificados": [
    "catalogo",
    "exemplo"
  ],
  "violacoes": []
}
```

## Como falha e o que o consumidor faz

O consumidor é quem chama o comando: uma pessoa ou a esteira de integração.

| O que acontece | O que a ferramenta faz | O que o consumidor faz |
| :---- | :---- | :---- |
| `bloco.json` ilegível | acusa `R02`; as regras que não dependem dele continuam | corrige o arquivo e roda de novo, porque as regras puladas podem ter mais a dizer |
| esquema do `catalogo` ausente, ilegível ou sem as listas que a `R02` usa | acusa uma `R02` em nome do `catalogo` e não aplica a `R02` aos demais | restaura o esquema antes de confiar no resto |
| arquivo `.py` ilegível, com erro de sintaxe ou aninhado demais para o analisador do Python, ou pasta interna sem permissão | acusa `R06` com o caminho e segue com os outros | corrige o arquivo ou a permissão |
| raiz inexistente | escreve o motivo no stderr e sai com 2, sem nada no stdout | corrige `--raiz` |
| a própria pasta `blocos/` ou a de um bloco sem permissão de leitura | pode encerrar com erro do Python, sem relatório e com código diferente de 0 | corrige a permissão |

Só o código 0 aprova. Com `--json`, confira o código de saída antes de ler o stdout, que fica vazio quando a raiz não existe.

## Versão e evolução do contrato

A versão é a constante `VERSAO`, em `verificador/__init__.py`. Hoje é `1.0.1`.

- O contrato é a linha de comando, os códigos de saída e `contrato/relatorio.schema.json`.
- O esquema do relatório não admite campo desconhecido. Campo novo pede a atualização do esquema na mesma versão.
- Remover ou mudar o sentido de campo, opção ou código de saída sobe o primeiro número.
- Regra nova pode reprovar um repositório que passava. Ela entra no `CHANGELOG.md` e pede ajuste do padrão de `regra` no esquema.
- O texto de `detalhe` é para pessoas e pode mudar. Programa lê `regra`, `arquivo` e `linha`.

## Como testar

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```

Os testes montam repositórios de exemplo em pasta temporária e não leem os blocos reais. Rodadas de 29 de dezembro de 2026, no Windows:

| Python | Resultado |
| :---- | :---- |
| 3.15.3 | 42 testes, `OK` |
| 3.11.9 | 42 testes, `OK` |

Em Linux, os testes desta pasta, a conferência do repositório, a subida com os exemplos e o aceite com falhas passaram em contêiner `python:3.11-slim` (3.11.18), como diz o [README da raiz](../../README.md); os exemplos com `curl` não foram repetidos um a um lá. A pasta sem permissão de leitura é testada com um substituto da listagem do sistema, e não com uma permissão real.
