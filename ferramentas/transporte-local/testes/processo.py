"""Sobe o transporte-local de verdade, em porta livre, para os testes."""
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

PASTA = Path(__file__).resolve().parent.parent


def ambiente(dados, porta=0):
    return {**os.environ, "TRANSPORTE_PORTA": str(porta), "TRANSPORTE_HOST": "127.0.0.1",
            "TRANSPORTE_DADOS": str(dados)}


def evento(id_="a-1", **extras):
    return {"specversion": "1.0", "id": id_, "source": "urn:teste", "type": "exemplo.teste.feito.v1", **extras}


def pedir_na_porta(porta, metodo, caminho, corpo=None):
    """Devolve status, corpo decodificado e tipo de conteúdo."""
    if corpo is not None and not isinstance(corpo, bytes):
        corpo = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
    pedido = urllib.request.Request(f"http://127.0.0.1:{porta}{caminho}", data=corpo, method=metodo)
    try:
        resposta = urllib.request.urlopen(pedido, timeout=15)
    except urllib.error.HTTPError as erro:
        resposta = erro
    with resposta:
        texto = resposta.read().decode("utf-8")
        return resposta.status, json.loads(texto) if texto else None, resposta.headers.get("Content-Type")


class Processo:
    def __init__(self, dados):
        self.linhas = []
        self._processo = subprocess.Popen(
            [sys.executable, "-m", "transporte_local"], cwd=PASTA, env=ambiente(dados),
            stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.anuncio = self._esperar_anuncio()
        self.porta = self.anuncio["porta"]
        self._leitor = threading.Thread(target=self._ler_stderr, daemon=True)
        self._leitor.start()

    def _esperar_anuncio(self):
        for linha in self._processo.stderr:
            self.linhas.append(linha)
            if json.loads(linha).get("mensagem") == "escutando":
                return json.loads(linha)
        self._processo.wait()
        self._processo.stderr.close()
        raise RuntimeError(f"o processo encerrou sem anunciar a porta: {self.linhas}")

    def _ler_stderr(self):
        for linha in self._processo.stderr:
            self.linhas.append(linha)

    def encerrar(self):
        self._processo.kill()
        self._processo.wait()
        self._leitor.join(5)
        self._processo.stderr.close()

    def pedir(self, metodo, caminho, corpo=None):
        return pedir_na_porta(self.porta, metodo, caminho, corpo)
