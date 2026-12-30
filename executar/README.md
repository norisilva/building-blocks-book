# executar

Scripts de apoio que sobem o desafio inteiro: o transporte, os blocos e o produto, cada um em seu processo. Eles não importam código de bloco. Falam com todos por HTTP.

```
python executar/subir.py
python executar/publicar_exemplos.py
```

O primeiro comando fica de pé até Ctrl+C. O segundo roda em outro terminal e publica `desafio/exemplos/` nos tópicos de entrada.

## subir.py

| Opção | Efeito |
| :---- | :---- |
| `--desafio PASTA` | pasta com `produto/` e `configuracao/`; o padrão é `desafio/esqueleto` |
| `--decisao ARQUIVO` | usa esse arquivo no lugar de `produto/decisao.py` |
| `--portas-livres` | usa portas livres; sem a opção, valem as portas de `docs/ARQUITETURA.md`, seção 7.7, e as variáveis `<BLOCO>_PORTA` |
| `--transporte externo --transporte-url URL` | usa um transporte que já está de pé, em vez do `transporte-local` |

- O desafio é copiado para uma pasta temporária ao subir. Depois de mudar `decisao.py` ou uma configuração, encerre e suba de novo.
- Os dados também ficam na pasta temporária, que some no fim. Cada execução começa vazia, salvo o que estiver em um transporte externo.
- O terminal mostra os endereços e, dos logs, só o que não é informativo.

## ambiente.py

A parte importável, para testes e para a prova de aceite:

```python
with Ambiente(Path("desafio/esqueleto"), ajustes={"ingestao": {"pausa": {"inicial_segundos": 0.2}}}) as ambiente:
    ambiente.enderecos["produto"]
    ambiente.parar("comunicacao")
    ambiente.iniciar("comunicacao")
```

`parar` encerra o processo sem aviso, como uma queda. `iniciar` religa com a mesma porta e os mesmos dados. `adiados=("comunicacao",)` deixa um processo fora da subida, para ser iniciado depois.

## Como falha

| Situação | O que acontece |
| :---- | :---- |
| Um processo não sobe em 60 segundos, a porta está ocupada ou a configuração é inválida | os que já subiram são encerrados, e a mensagem traz as últimas linhas do log dele; com a porta ocupada, ela diz isso e sugere `--portas-livres`; `subir.py` devolve 1 |
| Um processo cai depois de pronto | `subir.py` avisa e deixa os outros de pé; `Ambiente.caidos()` diz quais foram |
| `subir.py` é encerrado à força, sem Ctrl+C | os processos filhos podem continuar de pé, ocupando as portas, e precisam ser encerrados à mão; a pasta temporária `desafio-*` também fica |
| `publicar_exemplos.py` não alcança o transporte, ou o endereço é inválido | para no primeiro erro e devolve 1; os eventos já publicados ficam, e rodar de novo os publica outra vez |

## Testes

Na pasta `executar/`, com um desafio mínimo próprio em `testes/`. Os testes sobem os blocos de verdade em portas livres:

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```
