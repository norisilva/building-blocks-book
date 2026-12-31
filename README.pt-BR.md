# Building Blocks

Idioma - [English](README.md) | [Português (BR)](README.pt-BR.md)

<a href="https://norisilva.github.io"><img src="docs/assets/book-cover.jpg" alt="Capa do livro Building Blocks com IA, de Nori Silva" width="260" align="right"></a>

**Quando a IA escreve código em minutos, copiar nunca foi tão barato. Quem cuida do que se repete?**

Este é o código que acompanha o livro **Building Blocks com IA: a estratégia que não começa do zero**, de [Nori Silva](https://norisilva.github.io), para gestores de tecnologia e engenheiros líderes.

Aqui você roda os blocos. No livro estão as razões por trás deles: a escolha, o preço de cada caminho e a pergunta que ajuda a decidir.

## O Livro

- **O que é um building block**, e o que o separa de uma biblioteca, de um template ou de um microsserviço.
- **Quanto ele custa**: o risco que uma capacidade compartilhada concentra em execução, e quando é melhor não criá-la.
- **O que a IA muda** quando escrever código fica barato, dos guardrails determinísticos ao catálogo que os agentes conseguem ler.
- **Da página ao código**: o Capítulo 17 abre os cinco blocos deste repositório, e o Capítulo 18 entrega o desafio a você.

O livro não traz uma arquitetura pronta para copiar. Ele dá fundamento para decidir, e para discordar.

## Cinco Blocos, Um Desafio

| Bloco | O trabalho que ele tira do produto |
| --- | --- |
| [catalog](blocks/catalog/README.pt-BR.md) | Encontrar o que já existe, para pessoas e para agentes de IA |
| [ingestion](blocks/ingestion/README.pt-BR.md) | Receber eventos em formatos diferentes e entregá-los em um só |
| [idempotency](blocks/idempotency/README.pt-BR.md) | Reconhecer o que já foi processado |
| [distributor](blocks/distributor/README.pt-BR.md) | Levar cada decisão a quem precisa dela, só com os dados necessários |
| [communication](blocks/communication/README.pt-BR.md) | Avisar a pessoa pelo canal certo |

O [desafio](challenge/README.pt-BR.md) põe os cinco em torno de um produto em que falta uma peça: a regra de negócio. Essa quem escreve é você.

## Experimente

Basta ter Python 3.11 ou superior. A partir da raiz do repositório:

```bash
# Veja o fluxo inteiro funcionando, com a solução de referência
python challenge/acceptance --decision challenge/reference-solution/decision.py

# Agora escreva a sua regra em challenge/skeleton/product/decision.py e confira
python challenge/acceptance
```

Os blocos servem para estudar decisões e não estão prontos para produção. Para ir além, veja a [arquitetura](docs/pt-br/architecture.md), o [guia de Golden Path](docs/pt-br/golden-path.md) e o [guia de personalização](docs/pt-br/customization-guide.md).

## Como Contribuir

Contribuições são bem-vindas, e discordâncias também. Corrija um defeito, melhore um texto, proponha um bloco ou questione uma fronteira. O [guia de contribuição](CONTRIBUTING.pt-BR.md) mostra por onde começar.

## Licença

O código é aberto, sob a [Licença MIT](LICENSE). O texto e a capa do livro não fazem parte dela: todos os direitos reservados ao autor.
