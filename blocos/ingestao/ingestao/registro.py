"""Log em stderr: uma linha JSON por fato, sem conteúdo de data."""
import json
import sys
from datetime import datetime, timezone

from ingestao.carimbo import instante


def registrar(nivel, mensagem, evento=None, **extras):
    linha = {"quando": instante(datetime.now(timezone.utc)), "nivel": nivel, "bloco": "ingestao", "mensagem": mensagem}
    if evento:
        linha.update(evento_id=evento["id"], correlacao=evento["correlacao"])
    sys.stderr.write(json.dumps({**linha, **extras}) + "\n")
    sys.stderr.flush()
