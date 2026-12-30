"""Entrada do processo: configuração, porta, ciclo."""
import argparse
import json
import os
import sys
import threading
from pathlib import Path

from ingestao.ciclo import Ciclo
from ingestao.configuracao import ErroDeConfiguracao, carregar
from ingestao.registro import registrar
from ingestao.saude import Estado, ServidorDeSaude

CONFIGURACAO_INVALIDA = 2
PORTA_INDISPONIVEL = 3
DESCRITOR = Path(__file__).resolve().parents[1] / "bloco.json"


def principal():
    argumentos = argparse.ArgumentParser(prog="ingestao")
    argumentos.add_argument("--config", default=os.environ.get("INGESTAO_CONFIG"))
    try:
        config = _carregar(argumentos.parse_args().config)
        porta = _porta(os.environ.get("INGESTAO_PORTA", "8110"))
    except ErroDeConfiguracao as erro:
        registrar("erro", f"configuração inválida: {erro}")
        return CONFIGURACAO_INVALIDA
    versao = json.loads(DESCRITOR.read_text(encoding="utf-8-sig"))["versao"]
    estado = Estado(versao, ["transporte", "destino"] + ["idempotencia"] * bool(config["idempotencia"]))
    host = os.environ.get("INGESTAO_HOST", "127.0.0.1")
    try:
        servidor = ServidorDeSaude((host, porta), estado)
    except OSError as erro:
        registrar("erro", "a porta não pôde ser aberta", host=host, porta=porta, tipo=type(erro).__name__)
        return PORTA_INDISPONIVEL
    registrar("info", "escutando", host=host, porta=servidor.server_address[1])
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        Ciclo(config, estado).executar()
    except KeyboardInterrupt:
        registrar("info", "encerrado")
    return 0


def _carregar(caminho):
    if not caminho:
        raise ErroDeConfiguracao("informe --config ou INGESTAO_CONFIG")
    return carregar(caminho, os.environ)


def _porta(texto):
    if not texto.isascii() or not texto.isdigit() or int(texto) > 65535:
        raise ErroDeConfiguracao("INGESTAO_PORTA: precisa ser inteiro entre 0 e 65535")
    return int(texto)


if __name__ == "__main__":
    sys.exit(principal())
