"""Identidade do próprio bloco: onde ele mora, a versão e o log."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

NOME = "catalogo"
PASTA = Path(__file__).resolve().parent.parent
PASTA_DE_CONTRATOS = PASTA / "contrato"


def ler_json(caminho):
    """Lê JSON em UTF-8, com ou sem marca de ordem de bytes. Falha com OSError ou ValueError."""
    return interpretar_json(Path(caminho).read_text(encoding="utf-8-sig"))


def interpretar_json(texto):
    """Só aceita o que pode ser devolvido como JSON em UTF-8: NaN, infinito e substituto solto falham."""
    try:
        conteudo = json.loads(texto)
        json.dumps(conteudo, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return conteudo
    except RecursionError as erro:
        raise ValueError("JSON com aninhamento excessivo") from erro


def versao():
    """A versão está só no bloco.json; sem ele, o processo diz que não a conhece."""
    try:
        return ler_json(PASTA / "bloco.json")["versao"]
    except (OSError, ValueError, KeyError, TypeError):
        return "desconhecida"


def registrar(nivel, mensagem, **campos):
    quando = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    linha = json.dumps({"quando": quando, "nivel": nivel, "bloco": NOME, "mensagem": mensagem, **campos})
    sys.stderr.write(linha + "\n")
    sys.stderr.flush()
