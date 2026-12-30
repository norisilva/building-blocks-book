"""Inicia o transporte-local: python -m transporte_local"""
import os
import sqlite3
import sys
from pathlib import Path

from .armazem import Armazem
from .servidor import Servidor, registrar

SAIDA_FALHA_DE_ARMAZENAMENTO = 1
SAIDA_CONFIGURACAO_INVALIDA = 2
SAIDA_PORTA_INDISPONIVEL = 3


def ler_porta():
    texto = os.environ.get("TRANSPORTE_PORTA", "8090")
    porta = int(texto) if texto.isascii() and texto.isdigit() and len(texto) <= 5 else -1
    return porta if 0 <= porta <= 65535 else None


def principal():
    porta = ler_porta()
    if porta is None:
        registrar("erro", "TRANSPORTE_PORTA deve ser inteiro entre 0 e 65535")
        return SAIDA_CONFIGURACAO_INVALIDA
    host = os.environ.get("TRANSPORTE_HOST", "127.0.0.1")
    dados = Path(os.environ.get("TRANSPORTE_DADOS", "dados-locais"))
    try:
        dados.mkdir(parents=True, exist_ok=True)
        armazem = Armazem(dados / "transporte.sqlite")
    except (OSError, sqlite3.Error) as falha:
        registrar("erro", "não foi possível abrir o armazenamento", erro=type(falha).__name__)
        return SAIDA_FALHA_DE_ARMAZENAMENTO
    try:
        servidor = Servidor((host, porta), armazem)
    except OSError as falha:
        registrar("erro", "não foi possível abrir a porta", porta=porta, erro=type(falha).__name__)
        return SAIDA_PORTA_INDISPONIVEL
    registrar("info", "escutando", host=host, porta=servidor.server_address[1])
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(principal())
