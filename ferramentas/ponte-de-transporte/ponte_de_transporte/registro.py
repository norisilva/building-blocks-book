"""Log em JSON, uma linha por registro, no stderr."""
import json
import sys
import time

from . import NOME


def instante(segundos):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(segundos))


def registrar(nivel, mensagem, **campos):
    linha = {"quando": instante(time.time()), "nivel": nivel, "bloco": NOME, "mensagem": mensagem, **campos}
    print(json.dumps(linha), file=sys.stderr, flush=True)
