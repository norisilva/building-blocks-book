"""A regra de negócio do produto. É o único arquivo que o leitor escreve."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Decisao:
    """O resultado da análise. O motivo tem de 1 a 200 caracteres, sem dado pessoal."""

    aceito: bool
    motivo: str


def decidir(pedido: dict) -> Decisao:
    """Aceita ou recusa um pedido, conforme desafio/REGRAS.md.

    O pedido já chega conferido e no formato do domínio:

        {
            "identificador": "pedido-0001",
            "valor_centavos": 12500,
            "canal_origem": "canal-a",
            "contato": {"email": "pessoa@example.com", "telefone": None},
        }

    valor_centavos é inteiro, de zero para cima. canal_origem é canal-a, canal-b
    ou canal-c. O mesmo pedido leva sempre à mesma decisão: a função não lê
    arquivo, não abre conexão e não depende da hora.

    Exemplo de retorno: Decisao(aceito=True, motivo="dentro do limite")
    """
    raise NotImplementedError("escreva decidir em desafio/esqueleto/produto/decisao.py")
