"""Sobe o desafio inteiro e fica de pé até Ctrl+C: python executar/subir.py"""

import argparse
import json
import signal
import sys
import time
from pathlib import Path

from ambiente import RAIZ, Ambiente, ErroDeAmbiente


def ler_argumentos():
    analisador = argparse.ArgumentParser(description="Sobe o transporte, os blocos e o produto do desafio.")
    analisador.add_argument("--desafio", type=Path, default=RAIZ / "desafio/esqueleto",
                            help="pasta com produto/ e configuracao/")
    analisador.add_argument("--decisao", type=Path, help="arquivo que substitui produto/decisao.py")
    analisador.add_argument("--portas-livres", action="store_true", help="usa portas livres em vez das padrão")
    analisador.add_argument("--transporte", choices=("local", "externo"), default="local")
    analisador.add_argument("--transporte-url", help="endereço do transporte externo")
    opcoes = analisador.parse_args()
    if (opcoes.transporte == "externo") != bool(opcoes.transporte_url):
        analisador.error("--transporte externo e --transporte-url são usados juntos")
    return opcoes


def mostrar_problema(nome, linha):
    """Mostra o que o processo registrou, menos o que é só informação."""
    try:
        informativo = json.loads(linha).get("nivel") == "info"
    except (ValueError, AttributeError):
        informativo = False
    if not informativo:
        print(f"[{nome}] {linha}", file=sys.stderr, flush=True)


def manter_de_pe(ambiente):
    avisados = set()
    while True:
        for nome in set(ambiente.caidos()) - avisados:
            avisados.add(nome)
            print(f"{nome} terminou", file=sys.stderr, flush=True)
        time.sleep(0.5)


def interromper(*_):
    raise KeyboardInterrupt


def principal():
    for saida in (sys.stdout, sys.stderr):
        saida.reconfigure(encoding="utf-8", errors="backslashreplace")
    opcoes = ler_argumentos()
    for nome in ("SIGTERM", "SIGBREAK"):  # SIGBREAK só existe no Windows
        if hasattr(signal, nome):
            signal.signal(getattr(signal, nome), interromper)
    try:
        with Ambiente(opcoes.desafio, opcoes.decisao, opcoes.portas_livres,
                      opcoes.transporte_url, ao_registrar=mostrar_problema) as ambiente:
            for nome, url in ambiente.enderecos.items():
                print(f"{nome:<18}{url}")
            print("Tudo pronto. Ctrl+C encerra.", flush=True)
            manter_de_pe(ambiente)
    except ErroDeAmbiente as erro:
        print(erro, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(principal())
