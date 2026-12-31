# Como Contribuir

Idioma - [English](CONTRIBUTING.md) | [Português (BR)](CONTRIBUTING.pt-BR.md)

Obrigado pelo interesse. Issues e pull requests são bem-vindos em português ou em inglês.

## Por Onde Começar

- **Achou um defeito?** Abra uma issue com o comando que rodou, o que esperava e o que aconteceu.
- **Discorda de uma fronteira ou decisão?** Abra uma issue com o caso em que ela falha. Os [registros de decisão](docs/pt-br/adrs/001-building-block-definition.md) mostram as razões até aqui.
- **Quer propor um bloco?** Abra uma issue antes de escrever código e diga quais produtos o usariam e o que ele se recusa a fazer.
- **Correção pequena?** Mande o pull request direto.

## Antes do Pull Request

Escreva o teste primeiro, mantenha a mudança pequena e rode, a partir da raiz do repositório:

```bash
python -m bb verify
python -m bb test
python challenge/acceptance --decision challenge/reference-solution/decision.py --with-failures
```

## O que Mantemos

- Nenhum bloco importa código de outro bloco.
- O modo local usa só a biblioteca padrão do Python.
- Código, contratos e logs ficam em inglês. A documentação muda nos dois idiomas, inglês e português, no mesmo pull request.
- Os exemplos são hipotéticos, sem dados de empresas ou pessoas reais.

Ao contribuir, você concorda em publicar a sua contribuição sob a [Licença MIT](LICENSE).
