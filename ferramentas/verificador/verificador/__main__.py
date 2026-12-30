"""Linha de comando: `python -m verificador [--raiz <pasta>] [--json]`."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from verificador.regras import REGRAS, listar_blocos, verificar_esquema

RAIZ_PADRAO = Path(__file__).resolve().parents[3]


def verificar(raiz):
    pasta_blocos = raiz / "blocos"
    blocos = listar_blocos(pasta_blocos)
    violacoes = verificar_esquema(pasta_blocos)
    violacoes += [violacao for bloco in blocos for regra in REGRAS for violacao in regra(bloco)]
    return [bloco.name for bloco in blocos], violacoes


def montar_relatorio(blocos, violacoes):
    return {
        "aprovado": not violacoes,
        "blocos_verificados": blocos,
        "violacoes": [{campo: valor for campo, valor in asdict(violacao).items() if valor is not None}
                      for violacao in violacoes],
    }


def main():
    # Em cano, no Windows, a codificação padrão não é UTF-8 e estraga os acentos.
    for saida in (sys.stdout, sys.stderr):
        saida.reconfigure(encoding="utf-8", errors="backslashreplace")
    analisador = argparse.ArgumentParser(prog="verificador", description="Confere as convenções dos blocos.")
    analisador.add_argument("--raiz", type=Path, default=RAIZ_PADRAO, help="pasta do repositório")
    analisador.add_argument("--json", action="store_true", help="escreve o relatório em JSON")
    opcoes = analisador.parse_args()
    if not opcoes.raiz.is_dir():
        print(f"a raiz não existe: {opcoes.raiz}", file=sys.stderr)
        return 2
    blocos, violacoes = verificar(opcoes.raiz.resolve())
    if opcoes.json:
        print(json.dumps(montar_relatorio(blocos, violacoes), ensure_ascii=False, indent=2))
    else:
        for violacao in violacoes:
            print(f"{violacao.bloco}: {violacao.regra}: {violacao.detalhe}")
    return 1 if violacoes else 0


if __name__ == "__main__":
    sys.exit(main())
