"""Dados e processo de apoio aos testes."""

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from testes.transporte_falso import TransporteFalso

PASTA = Path(__file__).resolve().parent.parent
RASTRO = "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01"


def evento(**mudancas):
    base = {
        "specversion": "1.0",
        "id": "dde4ab37-1000-5804-8f09-54bc21b380cb",
        "source": "urn:bloco:ingestao:produto-exemplo",
        "type": "exemplo.analise.decidida.v1",
        "time": "2030-01-15T12:00:00Z",
        "subject": "pedido-0001",
        "correlacao": "c-1",
        "traceparent": RASTRO,
        "recebidoem": "2030-01-15T12:00:00Z",
        "entregas": 1,
        "data": {"identificador": "pedido-0001", "decisao": "aceito", "valor_centavos": 12500},
    }
    base.update(mudancas)
    return {chave: valor for chave, valor in base.items() if valor is not ...}


def destino(nome, **mudancas):
    return {
        "nome": nome,
        "topico": f"{nome}.saida",
        "tipo": f"exemplo.{nome}.registrado.v1",
        "mapa": {"referencia": "$.identificador"},
        **mudancas,
    }


def configuracao(*destinos, **mudancas):
    return {
        "assinatura": "distribuidor-teste",
        "origem": {"topico": "analises.decididas"},
        "destinos": list(destinos) or [destino("contabil"), destino("analitico")],
        "leitura": {"espera_segundos": 0.2},
        "pausa": {"inicial_segundos": 0.2, "maxima_segundos": 0.8},
        **mudancas,
    }


def esperar(condicao, prazo=10):
    limite = time.monotonic() + prazo
    while time.monotonic() < limite:
        valor = condicao()
        if valor:
            return valor
        time.sleep(0.02)
    raise AssertionError("a condição não se cumpriu no prazo")


class Processo:
    """Sobe o bloco de verdade e guarda as linhas do stderr."""

    def __init__(self, caminho, url="http://127.0.0.1:9", porta=0):
        ambiente = {
            **os.environ,
            "DISTRIBUIDOR_PORTA": str(porta),
            "DISTRIBUIDOR_HOST": "127.0.0.1",
            "TRANSPORTE_URL": url,
        }
        self.linhas = []
        self._anuncios = queue.Queue()
        self.popen = subprocess.Popen(
            [sys.executable, "-m", "distribuidor", "--config", str(caminho)],
            cwd=PASTA, env=ambiente, stderr=subprocess.PIPE, encoding="utf-8",
        )
        self._leitor = threading.Thread(target=self._ler_stderr, daemon=True)
        self._leitor.start()

    def _ler_stderr(self):
        for linha in self.popen.stderr:
            self.linhas.append(linha)
            if '"escutando"' in linha:
                self._anuncios.put(json.loads(linha))

    def anuncio(self):
        return self._anuncios.get(timeout=10)

    def codigo_de_saida(self):
        codigo = self.popen.wait(timeout=10)
        self._leitor.join(timeout=5)
        return codigo

    def encerrar(self):
        if self.popen.poll() is None:
            self.popen.kill()
        self.popen.wait(timeout=10)
        self._leitor.join(timeout=5)
        self.popen.stderr.close()


class CasoComServico(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.caminho = Path(pasta.name) / "configuracao.json"
        self.transporte = TransporteFalso()
        self.addCleanup(lambda: self.transporte.encerrar())

    def subir(self, config=None, codificacao="utf-8", porta=0):
        texto = json.dumps(config or configuracao(), ensure_ascii=False)
        self.caminho.write_text(texto, encoding=codificacao)
        processo = Processo(self.caminho, self.transporte.url, porta)
        self.addCleanup(processo.encerrar)
        return processo

    def subir_pronto(self, config=None, **opcoes):
        processo = self.subir(config, **opcoes)
        self.porta = processo.anuncio()["porta"]
        esperar(lambda: self.saude()["pronto"])
        return processo

    def saude(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.porta}/saude", timeout=5) as resposta:
            return json.load(resposta)

    def esperar_contador(self, nome, valor):
        return esperar(lambda: self.saude()["contadores"][nome] >= valor and self.saude())
