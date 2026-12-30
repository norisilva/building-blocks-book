"""Ponto de entrada: python -m produto, a partir da pasta que contém produto/."""
import json
import os
import sys
from datetime import datetime, timezone

from produto.decisao import decidir
from produto.servidor import Servidor

CONFIGURACAO_INVALIDA = 2
PORTA_OCUPADA = 3


def registrar(nivel, mensagem, **campos):
    """Escreve uma linha JSON no stderr. Campo nulo fica de fora."""
    quando = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    linha = {"quando": quando, "nivel": nivel, "bloco": "produto", "mensagem": mensagem}
    linha.update((campo, valor) for campo, valor in campos.items() if valor is not None)
    sys.stderr.write(json.dumps(linha) + "\n")
    sys.stderr.flush()


def ler_porta():
    texto = os.environ.get("PRODUTO_PORTA", "8200")
    if not (texto.isascii() and texto.isdigit() and int(texto) <= 65535):
        raise ValueError("PRODUTO_PORTA precisa ser inteiro entre 0 e 65535")
    return int(texto)


def principal():
    try:
        porta = ler_porta()
    except ValueError as erro:
        registrar("erro", str(erro))
        return CONFIGURACAO_INVALIDA
    host = os.environ.get("PRODUTO_HOST", "127.0.0.1")
    try:
        servidor = Servidor((host, porta), decidir, registrar)
    except OSError:
        registrar("erro", "a porta nao pode ser aberta", host=host, porta=porta)
        return PORTA_OCUPADA
    with servidor:
        registrar("info", "escutando", host=host, porta=servidor.server_address[1])
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(principal())
