"""Publica os eventos de exemplo nos tópicos de entrada: python executar/publicar_exemplos.py"""

import argparse
import json
import sys
from pathlib import Path

from ambiente import RAIZ, chamar


def publicar(pasta, transporte_url):
    """Publica cada pedidos-<canal>.json em pedidos.<canal>. Devolve a contagem por tópico."""
    contagem = {}
    for arquivo in sorted(Path(pasta).glob("pedidos-*.json")):
        topico = arquivo.stem.replace("-", ".", 1)
        eventos = json.loads(arquivo.read_text(encoding="utf-8-sig"))
        for evento in eventos:
            chamar("POST", f"{transporte_url.rstrip('/')}/v1/topicos/{topico}/mensagens",
                   evento, "application/cloudevents+json")
        contagem[topico] = len(eventos)
    return contagem


def principal():
    for saida in (sys.stdout, sys.stderr):
        saida.reconfigure(encoding="utf-8", errors="backslashreplace")
    analisador = argparse.ArgumentParser(description="Publica os eventos de exemplo do desafio.")
    analisador.add_argument("--transporte-url", default="http://127.0.0.1:8090")
    analisador.add_argument("--exemplos", type=Path, default=RAIZ / "desafio/exemplos")
    opcoes = analisador.parse_args()
    try:
        contagem = publicar(opcoes.exemplos, opcoes.transporte_url)
    except (OSError, ValueError) as erro:
        print(f"não foi possível publicar em {opcoes.transporte_url}: {erro}", file=sys.stderr)
        return 1
    if not contagem:
        print(f"nenhum arquivo pedidos-*.json em {opcoes.exemplos}", file=sys.stderr)
        return 1
    for topico, total in contagem.items():
        print(f"{topico}: {total} eventos publicados")
    return 0


if __name__ == "__main__":
    sys.exit(principal())
