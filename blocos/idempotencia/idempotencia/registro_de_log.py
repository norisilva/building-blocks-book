"""Log em JSON, uma linha por fato, no stderr."""
import json
import sys
import threading
from datetime import datetime, timezone

_trava = threading.Lock()


def instante(segundos=None):
    momento = datetime.now(timezone.utc) if segundos is None else datetime.fromtimestamp(segundos, timezone.utc)
    return momento.strftime("%Y-%m-%dT%H:%M:%SZ")


def registrar(nivel, mensagem, **extras):
    fato = {"quando": instante(), "nivel": nivel, "bloco": "idempotencia", "mensagem": mensagem, **extras}
    with _trava:
        sys.stderr.write(json.dumps(fato) + "\n")
        sys.stderr.flush()
