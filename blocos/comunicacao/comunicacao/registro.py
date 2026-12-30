"""Log do bloco: uma linha JSON por fato, no stderr, sem conteúdo de evento."""

import json
import sys
from datetime import datetime, timezone

BLOCO = "comunicacao"


def agora():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def registrar(nivel, mensagem, **campos):
    linha = {"quando": agora(), "nivel": nivel, "bloco": BLOCO, "mensagem": mensagem, **campos}
    sys.stderr.write(json.dumps(linha) + "\n")
    sys.stderr.flush()
