"""A prova de ponta a ponta do desafio: python desafio/aceite [--decisao ARQUIVO] [--com-falhas]"""
import argparse
import sys
from pathlib import Path

from fluxo import AceiteFalhou, conferir_fluxo
from ambiente import ErroDeAmbiente
from falhas import rodar


def ler_argumentos():
    analisador = argparse.ArgumentParser(prog="python desafio/aceite", description="Confere o desafio de ponta a ponta.")
    analisador.add_argument("--decisao", type=Path, help="arquivo usado no lugar de desafio/esqueleto/produto/decisao.py")
    analisador.add_argument("--transporte-url", help="usa um transporte que já está de pé")
    analisador.add_argument("--com-falhas", action="store_true", help="confere também repetição, paradas e exceção")
    opcoes = analisador.parse_args()
    if opcoes.com_falhas and opcoes.transporte_url:
        analisador.error("--com-falhas sobe um transporte por cenário e não aceita --transporte-url")
    return opcoes


def principal():
    for saida in (sys.stdout, sys.stderr):
        saida.reconfigure(encoding="utf-8", errors="backslashreplace")
    opcoes = ler_argumentos()
    try:
        conferir_fluxo(opcoes.decisao, opcoes.transporte_url)
    except (AceiteFalhou, ErroDeAmbiente, OSError) as erro:
        print(f"aceite falhou: {erro}", file=sys.stderr)
        return 1
    print("ok: critérios 7 a 14, fluxo completo", flush=True)
    houve_falha = False
    for nome, falha in rodar(opcoes.decisao) if opcoes.com_falhas else ():
        houve_falha |= falha is not None
        print(f"falhou: {nome}: {falha!r}" if falha else f"ok: {nome}", flush=True)
    print("aceite falhou" if houve_falha else "aceite passou")
    return 1 if houve_falha else 0


if __name__ == "__main__":
    sys.exit(principal())
