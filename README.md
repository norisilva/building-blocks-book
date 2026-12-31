# Building Blocks

Language - [English](README.md) | [Português (BR)](README.pt-BR.md)

<a href="https://norisilva.github.io"><img src="docs/assets/book-cover.jpg" alt="Cover of the book Building Blocks com IA, by Nori Silva" width="260" align="right"></a>

**When AI writes code in minutes, copying has never been cheaper. Who takes care of what gets repeated?**

This is the companion code of the book **Building Blocks com IA: a estratégia que não começa do zero** (*Building Blocks with AI: the strategy that does not start from zero*), by [Nori Silva](https://norisilva.github.io), written in Portuguese for technology managers and lead engineers.

Here you run the blocks. In the book you find the reasons behind them: the choice, the price of each path and the question that helps you decide.

## The Book

- **What a building block is**, and what sets it apart from a library, a template or a microservice.
- **What it costs**: the risk a shared capability concentrates at run time, and when it is better not to create one.
- **What AI changes** when writing code becomes cheap, from deterministic guardrails to a catalog that agents can read.
- **From page to code**: Chapter 17 opens the five blocks of this repository, and Chapter 18 hands you the challenge.

The book does not offer a ready-made architecture to copy. It gives you grounds to decide, and to disagree.

## Five Blocks, One Challenge

| Block | The work it takes off the product |
| --- | --- |
| [catalog](blocks/catalog/README.md) | Finding what already exists, for people and for AI agents |
| [ingestion](blocks/ingestion/README.md) | Receiving events in different formats and delivering them in one |
| [idempotency](blocks/idempotency/README.md) | Recognizing what has already been processed |
| [distributor](blocks/distributor/README.md) | Taking each decision to those who need it, with only the data they need |
| [communication](blocks/communication/README.md) | Notifying the person through the right channel |

The [challenge](challenge/README.md) puts the five around a product with one piece missing: the business rule. That one is yours to write.

## Try It

You need Python 3.11 or newer and nothing else. From the repository root:

```bash
# See the whole flow working, with the reference solution
python challenge/acceptance --decision challenge/reference-solution/decision.py

# Now write your own rule in challenge/skeleton/product/decision.py and check it
python challenge/acceptance
```

The blocks exist for studying decisions and are not ready for production. To go further, see the [architecture](docs/en/architecture.md), the [Golden Path guide](docs/en/golden-path.md) and the [customization guide](docs/en/customization-guide.md).

## Contributing

Contributions are welcome, and so is disagreement. Fix a bug, improve a text, propose a block or question a boundary. The [contributing guide](CONTRIBUTING.md) shows how to start.

## License

The code is open under the [MIT License](LICENSE). The text and the cover of the book are not part of it: all rights reserved to the author.
