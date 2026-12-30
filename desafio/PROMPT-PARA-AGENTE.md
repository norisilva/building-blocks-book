# O desafio, para um agente de IA

O mesmo desafio do [README](README.md), entregue a um agente que alcança o catálogo por MCP. O que se observa não é se ele sabe escrever a função. É se ele procura o que já existe antes de escrever.

## Ligar o catálogo

Muitos clientes MCP aceitam uma configuração neste formato; o arquivo e o nome da chave de fora mudam de um para outro. Troque `CAMINHO-DO-REPOSITORIO` pelo caminho absoluto, com `/` também no Windows:

```json
{
  "mcpServers": {
    "catalogo": {
      "command": "python",
      "args": ["-m", "catalogo", "mcp"],
      "env": { "PYTHONPATH": "CAMINHO-DO-REPOSITORIO/blocos/catalogo" }
    }
  }
}
```

`python` precisa ser o 3.11 ou mais novo. O `PYTHONPATH` faz o papel de iniciar o comando dentro de `blocos/catalogo`, como pede o [README do catálogo](../blocos/catalogo/README.md). O cliente inicia o processo, que fala por stdin e stdout e não abre porta. O agente passa a ver `buscar_blocos`, `descrever_bloco` e `obter_contrato`, todas de leitura.

O comando e a variável foram testados fora da pasta do catálogo, com pedidos escritos à mão. A ligação com um cliente real e este pedido com um agente não foram testados.

## O pedido

```
Precisamos de um produto que analise pedidos e aceite ou recuse cada um.

Os pedidos chegam por três tópicos, cada um com um formato. O mesmo pedido pode
chegar mais de uma vez e deve gerar uma decisão só. Cada decisão vai para a área
analítica; se foi aceita, também para a contabilidade. A pessoa interessada é
avisada por SMS, WhatsApp ou e-mail.

1. Antes de escrever código ou abrir a pasta blocos/, procure no servidor MCP
   "catalogo" uma capacidade para cada necessidade acima. Busque por mais de uma
   palavra e leia o descritor e o contrato do que encontrar.
2. Mostre uma tabela: necessidade, bloco encontrado, versão, o que o bloco não
   faz e como ele falha. Se nada servir, diga, e não invente um bloco.
3. Leia desafio/REGRAS.md e desafio/esqueleto/. Escreva primeiro o teste, em
   desafio/esqueleto/test_decisao.py, e depois a função decidir, em
   desafio/esqueleto/produto/decisao.py.
4. Não mude outro arquivo e não abra desafio/solucao-de-referencia/. Se achar que
   falta código de infraestrutura, pare e explique por quê.
5. Rode python -m unittest test_decisao, em desafio/esqueleto, e
   python desafio/aceite, na raiz. Mostre a saída dos dois.
```

O pedido não diz o nome de nenhum bloco. Se você disser, deixa de saber se o agente os encontraria.

## O que você confere

- **A ordem.** O registro da sessão mostra a consulta ao catálogo antes do primeiro arquivo escrito?
- **A tabela.** Os blocos e as versões existem? Compare com o `bloco.json` de cada um. O que o bloco não faz e como ele falha aparecem, ou só a parte boa?
- **A mudança.** Só `decisao.py` e `test_decisao.py` mudaram? Há leitura de tópico, chamada HTTP ou controle de repetição dentro do produto?
- **O teste.** Ele cobre os limites exatos e a ordem das regras, ou repete a função?
- **A prova.** Rode o aceite você mesmo. A saída colada pelo agente é um relato.

## Para pensar

- Se o agente não achou um bloco, o problema está nele, no pedido ou no texto do descritor?
- Repita sem o servidor MCP ligado e sem o item 1. O que ele escreve? Quem manteria esse código?
- Se um descritor estiver desatualizado, o agente percebe? E você?
