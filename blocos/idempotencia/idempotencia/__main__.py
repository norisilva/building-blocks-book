"""Ponto de entrada: python -m idempotencia."""
import json
import os
import re
import sys
from pathlib import Path

from idempotencia.armazem import ArmazemSqlite, ArmazenamentoIndisponivel
from idempotencia.registro_de_log import registrar
from idempotencia.servidor import Servidor

DESCRITOR = Path(__file__).resolve().parent.parent / "bloco.json"
CONFIGURACAO_INVALIDA = 2
PORTA_OCUPADA = 3


def ler_versao(descritor=DESCRITOR):
    try:
        return json.loads(descritor.read_text(encoding="utf-8-sig"))["versao"]
    except FileNotFoundError:
        return "desconhecida"


def ler_porta():
    texto = os.environ.get("IDEMPOTENCIA_PORTA", "8120")
    if not re.fullmatch(r"[0-9]{1,5}", texto) or int(texto) > 65535:
        raise ValueError("IDEMPOTENCIA_PORTA precisa ser inteiro entre 0 e 65535")
    return int(texto)


def principal():
    try:
        porta = ler_porta()
        dados = Path(os.environ.get("IDEMPOTENCIA_DADOS", "dados-locais"))
        armazem = ArmazemSqlite(dados / "chaves.sqlite")
    except ValueError as erro:
        registrar("erro", str(erro))
        return CONFIGURACAO_INVALIDA
    except ArmazenamentoIndisponivel:
        registrar("erro", "IDEMPOTENCIA_DADOS: o arquivo chaves.sqlite nao pode ser aberto")
        return CONFIGURACAO_INVALIDA
    host = os.environ.get("IDEMPOTENCIA_HOST", "127.0.0.1")
    try:
        servidor = Servidor((host, porta), armazem, ler_versao(), registrar)
    except OSError:
        registrar("erro", "a porta nao pode ser aberta", host=host, porta=porta)
        return PORTA_OCUPADA
    with servidor:
        registrar("info", "escutando", host=host, porta=servidor.server_address[1])
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(principal())
