"""Ponto de entrada: `python -m catalogo` serve HTTP, `python -m catalogo mcp` serve MCP por stdio."""

import os
import sys
from pathlib import Path

from catalogo.bloco import PASTA, registrar
from catalogo.descritores import carregar
from catalogo.rotas import Servidor
from catalogo.servidor_mcp import ServidorMcp

CONFIGURACAO_INVALIDA, PORTA_INDISPONIVEL = 2, 3


def principal(argumentos):
    if argumentos not in ([], ["mcp"]):
        registrar("erro", "argumento desconhecido: use nenhum, para HTTP, ou mcp")
        return CONFIGURACAO_INVALIDA
    if argumentos == ["mcp"]:
        ServidorMcp(_carregar()).servir(sys.stdin.buffer, sys.stdout.buffer)
        return 0
    return _servir_http()


def _servir_http():
    try:
        porta = _porta()
    except ValueError:
        registrar("erro", "CATALOGO_PORTA precisa ser um inteiro de 0 a 65535")
        return CONFIGURACAO_INVALIDA
    host = os.environ.get("CATALOGO_HOST") or "127.0.0.1"
    catalogo = _carregar()
    try:
        servidor = Servidor((host, porta), catalogo)
    except OSError:
        registrar("erro", "a porta não pode ser aberta", host=host, porta=porta)
        return PORTA_INDISPONIVEL
    with servidor:
        registrar("info", "escutando", host=host, porta=servidor.server_port)
        servidor.serve_forever()
    return 0


def _porta():
    porta = int(os.environ.get("CATALOGO_PORTA", "8100"))
    if not 0 <= porta <= 65535:
        raise ValueError(porta)
    return porta


def _carregar():
    raizes = os.environ.get("CATALOGO_RAIZES") or str(PASTA.parent)
    catalogo = carregar([Path(raiz) for raiz in raizes.split(os.pathsep) if raiz])
    for recusado in catalogo.recusados:
        registrar("aviso", "descritor recusado", **recusado)
    return catalogo


if __name__ == "__main__":
    sys.stderr.reconfigure(newline="\n")  # no Windows, o modo texto gravaria \r\n
    try:
        sys.exit(principal(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(0)
