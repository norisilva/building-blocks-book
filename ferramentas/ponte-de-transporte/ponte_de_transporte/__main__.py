"""Inicia a ponte: python -m ponte_de_transporte"""
import os
import re
import sys

from .emulador import conectar
from .registro import registrar

SAIDA_SEM_DEPENDENCIA = 1
SAIDA_CONFIGURACAO_INVALIDA = 2
SAIDA_PORTA_INDISPONIVEL = 3


def ler_porta():
    texto = os.environ.get("PONTE_PORTA", "8090")
    if not re.fullmatch(r"[0-9]{1,5}", texto) or int(texto) > 65535:
        raise ValueError("PONTE_PORTA deve ser inteiro entre 0 e 65535")
    return int(texto)


def ler_prefixo():
    prefixo = os.environ.get("PONTE_PREFIXO", "ponte")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,29}", prefixo):
        raise ValueError("PONTE_PREFIXO deve ter até 30 letras minúsculas, números ou hífens")
    return prefixo


def principal():
    try:
        porta, prefixo = ler_porta(), ler_prefixo()
        sns, sqs = conectar(os.environ.get("PONTE_ENDPOINT", "http://localhost:4566"))
    except ValueError as falha:  # EnderecoRecusado é um ValueError
        registrar("erro", str(falha))
        return SAIDA_CONFIGURACAO_INVALIDA
    except ImportError:
        registrar("erro", "falta a dependência: python -m pip install -r requirements.txt")
        return SAIDA_SEM_DEPENDENCIA
    from .filas import Filas
    from .servidor import Servidor
    host = os.environ.get("PONTE_HOST", "127.0.0.1")
    try:
        servidor = Servidor((host, porta), Filas(sns, sqs, prefixo))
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
