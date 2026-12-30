"""Inicia o bloco: python -m distribuidor --config exemplos/configuracao.json"""

import argparse
import json
import os
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from distribuidor.ciclo import Ciclo
from distribuidor.configuracao import ErroDeConfiguracao, carregar
from distribuidor.saude import Saude, ServidorDeSaude, registrar
from distribuidor.transporte import Transporte

DESCRITOR = Path(__file__).resolve().parent.parent / "bloco.json"


class _Argumentos(argparse.ArgumentParser):
    def error(self, message):
        raise ErroDeConfiguracao(f"argumentos: {message}")


def _ler_configuracao():
    argumentos = _Argumentos(prog="distribuidor")
    argumentos.add_argument("--config", default=os.environ.get("DISTRIBUIDOR_CONFIG"))
    caminho = argumentos.parse_args().config
    if not caminho:
        raise ErroDeConfiguracao("DISTRIBUIDOR_CONFIG: informe o arquivo de configuracao")
    porta = os.environ.get("DISTRIBUIDOR_PORTA") or "8130"
    if not (porta.isascii() and porta.isdigit() and int(porta) <= 65535):
        raise ErroDeConfiguracao("DISTRIBUIDOR_PORTA: deve ser inteiro entre 0 e 65535")
    host = os.environ.get("DISTRIBUIDOR_HOST") or "127.0.0.1"
    return carregar(caminho, os.environ.get("TRANSPORTE_URL")), (host, int(porta))


def principal():
    try:
        config, endereco = _ler_configuracao()
    except ErroDeConfiguracao as erro:
        registrar("erro", f"configuracao invalida: {erro}")
        return 2
    saude = Saude(json.loads(DESCRITOR.read_text(encoding="utf-8-sig"))["versao"])
    try:
        servidor = ServidorDeSaude(endereco, saude)
    except OSError as erro:
        registrar("erro", f"porta nao pode ser aberta ({type(erro).__name__})", porta=endereco[1])
        return 3
    registrar("info", "escutando", host=endereco[0], porta=servidor.server_address[1])
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    transporte = Transporte(config["transporte"]["url"], config["origem"]["topico"],
                            config["assinatura"])
    try:
        Ciclo(config, transporte, saude, registrar, lambda: datetime.now(timezone.utc),
              secrets.token_hex, time.sleep).executar()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(principal())
