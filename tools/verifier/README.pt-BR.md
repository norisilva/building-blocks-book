# Verificador

Verificador estático dos building blocks: 16 Architectural Fitness Functions (`R01` a `R16`) aplicadas a cada diretório sob `blocks/`. Usa apenas a biblioteca padrão e lê os blocos sem importá-los nem executá-los.

## Como executar

```
python -m bb verify
python -m bb verify --expect-blocks 5
python -m bb verify --json
python -m verifier --timeout 300
```

O código de saída `0` indica nenhuma violação, `1` indica ao menos uma violação e `2` indica que nenhum bloco foi encontrado ou que o número de blocos difere de `--expect-blocks`. Use `--expect-blocks` na integração contínua: sem ele, uma execução sobre uma árvore que perdeu blocos ainda termina com `0`.

## Limite de tempo

`python -m verifier` executa a verificação em um processo filho e espera por ele no máximo 120 segundos. `--timeout SECONDS` muda o limite; o valor é um número positivo. Quando o limite é atingido, o processo filho é encerrado, o comando imprime `verification timed out after <N> s: a schema pattern, example or source file is too expensive to verify` e termina com `1`. Com `--json`, a saída é um objeto com `ok` igual a `false` e a mesma linha em `error`, sem a lista de violações. O relatório não diz qual bloco ou arquivo estava sendo verificado. O limite vale para a execução inteira, não para cada bloco, e vale só para a linha de comando: uma chamada direta a `verify_all` não tem limite.

## O que as regras garantem

- `R02` valida cada `block.json` contra a cópia de `block.schema.json` que acompanha o verificador. Uma diferença entre essa cópia e `blocks/catalog/contracts/block.schema.json` já é uma violação, então editar o esquema do catálogo não desliga a regra.
- `R05` exige um contrato OpenAPI com ao menos uma operação com respostas e um esquema de configuração do tipo `object` com `properties` não vazio.
- `R06` aceita imports da biblioteca padrão, do próprio bloco e das dependências opcionais declaradas, estas só nos adaptadores de saída. Recusa os carregadores simples da biblioteca padrão (`importlib`, `pkgutil`, `runpy`, `zipimport`, `pydoc`) e um cookie de codificação do fonte diferente de `utf-8`, `ascii` ou `latin-1`.
- `R11` mantém a direção das dependências entre as camadas. Uma camada interna importa da raiz do pacote apenas constantes simples, e o `__init__.py` da raiz não importa `adapters` nem `application`. O domínio não chama `open`, `print` nem `input` e não importa módulos de E/S.
- `R13` valida os exemplos contra o esquema de configuração. Um `pattern` com mais de 256 caracteres, com retrovisor ou com repetição aninhada é relatado como `pattern too complex to verify` e não é executado; nenhum padrão é executado em um texto com mais de 4096 caracteres.

Entrada controlada pelo bloco nunca encerra a execução com traceback: um arquivo que uma regra não consegue avaliar vira violação dessa regra.

## O que o verificador não pega

O verificador protege contra o acoplamento acidental e o acoplamento simples. Ele é um filtro estático sobre nomes e instruções de import, não uma prova de isolamento, e não tenta vencer ofuscação deliberada. Estas formas passam:

- apelidos: ligar um módulo ou uma função proibidos a outro nome e usá-los por esse nome, inclusive um módulo alcançado como atributo de outro módulo;
- truques com `getattr`: montar em tempo de execução o nome de um módulo, de um builtin ou de um atributo, com `getattr`, `globals()`, `vars()` ou concatenação de strings;
- funções auxiliares da biblioteca padrão que importam por nome e não estão na lista acima;
- `subprocess` ou acesso por caminho de arquivo a outro bloco: iniciar o outro bloco como processo, ou ler os arquivos dele pelo caminho, a partir de uma camada em que E/S é permitida;
- no domínio, E/S por um módulo que não está na lista da `R11`. O `pathlib` não é acusado ali, porque um modelo de domínio do repositório usa `Path` como valor;
- um `pattern` lento que passa pela recusa estática, como alternativas sobrepostas dentro de uma repetição ou várias repetições adjacentes. Ele não é relatado como violação de `R13`: a linha de comando para no limite de tempo, e uma chamada direta a `verify_all` não retorna.

A revisão de código cobre o resto. Ampliar as listas a cada nova variante é uma corrida armamentista em que o verificador não entra: uma mudança que precisa de uma dessas formas para passar é uma mudança que a revisão deve questionar.
