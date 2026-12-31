# Contributing

Language - [English](CONTRIBUTING.md) | [Português (BR)](CONTRIBUTING.pt-BR.md)

Thank you for your interest. Issues and pull requests are welcome in English or Portuguese.

## Where to Start

- **Found a defect?** Open an issue with the command you ran, what you expected and what happened.
- **Disagree with a boundary or a decision?** Open an issue with the case in which it fails. The [decision records](docs/en/adrs/001-building-block-definition.md) show the reasons so far.
- **Want to propose a block?** Open an issue before writing code, and say which products would use it and what it refuses to do.
- **Small fix?** Send the pull request directly.

## Before the Pull Request

Write the test first, keep the change small and run, from the repository root:

```bash
python -m bb verify
python -m bb test
python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures
```

## What We Keep

- No block imports code from another block.
- Local mode uses only the Python standard library.
- Code, contracts and logs are in English. Documentation changes in both languages, English and Brazilian Portuguese, in the same pull request.
- Examples are hypothetical, with no data from real companies or people.

By contributing, you agree to release your contribution under the [MIT License](LICENSE).
