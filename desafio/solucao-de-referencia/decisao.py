"""Solução de referência: as regras de desafio/REGRAS.md."""
from dataclasses import dataclass

LIMITE_GERAL = 100_000
LIMITE_POR_CANAL = {"canal-c": 50_000}


@dataclass(frozen=True)
class Decisao:
    """O resultado da análise. O motivo tem de 1 a 200 caracteres, sem dado pessoal."""

    aceito: bool
    motivo: str


def decidir(pedido: dict) -> Decisao:
    """Aplica as regras na ordem de desafio/REGRAS.md. A primeira que casar decide."""
    valor = pedido["valor_centavos"]
    if valor == 0:
        return Decisao(aceito=False, motivo="valor zerado")
    if valor > LIMITE_GERAL:
        return Decisao(aceito=False, motivo="valor acima do limite")
    if valor > LIMITE_POR_CANAL.get(pedido["canal_origem"], LIMITE_GERAL):
        return Decisao(aceito=False, motivo="valor acima do limite do canal")
    return Decisao(aceito=True, motivo="dentro do limite")
