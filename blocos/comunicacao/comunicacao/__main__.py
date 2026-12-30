"""python -m comunicacao --config configuracao.json"""

import argparse
import os
import sys
import threading
import time
from pathlib import Path

from .ciclo import Ciclo
from .configuracao import ErroConfiguracao, carregar, ler_json
from .modelos import carregar_modelos
from .registro import registrar
from .saude import ServidorSaude
from .transporte import Transporte

DESCRITOR = Path(__file__).resolve().parents[1] / "bloco.json"
FALHA_INTERNA, CONFIGURACAO_INVALIDA, PORTA_INDISPONIVEL = 1, 2, 3


class _Argumentos(argparse.ArgumentParser):
    def error(self, message):
        raise ErroConfiguracao(f"argumentos: {message}")


def _ler_porta(ambiente):
    texto = ambiente.get("COMUNICACAO_PORTA", "8140")
    if not (texto.isascii() and texto.isdigit() and int(texto) <= 65535):
        raise ErroConfiguracao("COMUNICACAO_PORTA: esperado inteiro entre 0 e 65535")
    return int(texto)


def _preparar(ambiente):
    argumentos = _Argumentos(prog="comunicacao")
    argumentos.add_argument("--config", default=ambiente.get("COMUNICACAO_CONFIG"))
    caminho = argumentos.parse_args().config
    if not caminho:
        raise ErroConfiguracao("informe --config ou COMUNICACAO_CONFIG")
    config = carregar(caminho, ambiente)
    ciclo = Ciclo(config, carregar_modelos(config), Transporte(config), time.sleep)
    return ciclo, (ambiente.get("COMUNICACAO_HOST", "127.0.0.1"), _ler_porta(ambiente))


def principal():
    try:
        ciclo, endereco = _preparar(os.environ)
        versao = ler_json(DESCRITOR)["versao"]
    except ErroConfiguracao as erro:
        registrar("erro", f"configuracao invalida: {erro}")
        return CONFIGURACAO_INVALIDA
    try:
        servidor = ServidorSaude(endereco, versao, ciclo.situacao)
    except OSError:
        registrar("erro", "porta indisponivel", host=endereco[0], porta=endereco[1])
        return PORTA_INDISPONIVEL
    registrar("info", "escutando", host=endereco[0], porta=servidor.server_address[1])
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        while True:
            ciclo.passo()
    except KeyboardInterrupt:
        return 0
    except Exception as erro:  # o texto da exceção pode trazer dado do evento; só o tipo vai ao log
        registrar("erro", f"falha interna: {type(erro).__name__}")
        return FALHA_INTERNA


if __name__ == "__main__":
    sys.exit(principal())
