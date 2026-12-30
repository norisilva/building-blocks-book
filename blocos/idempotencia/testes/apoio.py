"""Apoio dos testes: relógio controlado, cliente HTTP e processo de verdade."""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

PASTA_DO_BLOCO = Path(__file__).resolve().parent.parent


class Relogio:
    def __init__(self):
        self.agora = 1_900_000_000.0

    def __call__(self):
        return self.agora

    def avancar(self, segundos):
        self.agora += segundos


class Resposta:
    def __init__(self, status, cabecalhos, corpo):
        self.status = status
        self.cabecalhos = cabecalhos
        self.json = json.loads(corpo) if corpo else None


class Cliente:
    def __init__(self, porta):
        self.porta = porta

    def pedir(self, metodo, caminho, corpo=None):
        conexao = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        try:
            if corpo is not None and not isinstance(corpo, bytes):
                corpo = json.dumps(corpo).encode()
            conexao.request(metodo, caminho, corpo)
            resposta = conexao.getresponse()
            return Resposta(resposta.status, resposta.headers, resposta.read())
        finally:
            conexao.close()

    def enviar_cru(self, pedido):
        """Envia os bytes, encerra só o envio e devolve a conexão ainda aberta para leitura."""
        conexao = socket.create_connection(("127.0.0.1", self.porta), timeout=10)
        conexao.sendall(pedido)
        conexao.shutdown(socket.SHUT_WR)
        return conexao

    def reservar(self, chave, corpo=None):
        return self.pedir("PUT", f"/v1/chaves/{chave}", corpo)

    def concluir(self, chave, dono):
        return self.pedir("POST", f"/v1/chaves/{chave}/conclusao", {"dono": dono})

    def liberar(self, chave, dono):
        return self.pedir("DELETE", f"/v1/chaves/{chave}?dono={dono}")

    def consultar(self, chave):
        return self.pedir("GET", f"/v1/chaves/{chave}")


class Processo:
    """Sobe `python -m idempotencia` e lê o stderr até a linha de anúncio."""

    def __init__(self, dados, porta=0):
        ambiente = {
            **os.environ,
            "IDEMPOTENCIA_PORTA": str(porta),
            "IDEMPOTENCIA_HOST": "127.0.0.1",
            "IDEMPOTENCIA_DADOS": str(dados),
        }
        self.linhas = []
        self._popen = subprocess.Popen(
            [sys.executable, "-m", "idempotencia"], cwd=PASTA_DO_BLOCO, env=ambiente,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.porta = self._esperar_anuncio()
        self._leitor = threading.Thread(target=self._drenar, daemon=True)
        self._leitor.start()

    def _esperar_anuncio(self):
        for linha in self._popen.stderr:
            self.linhas.append(linha)
            try:
                fato = json.loads(linha)
            except ValueError:
                continue
            if fato.get("mensagem") == "escutando":
                return fato["porta"]
        return None

    def _drenar(self):
        for linha in self._popen.stderr:
            self.linhas.append(linha)

    def esperar_codigo(self):
        return self._popen.wait(timeout=10)

    def encerrar(self):
        if self._popen.poll() is None:
            self._popen.kill()
        self._popen.wait(timeout=10)
        self._leitor.join(timeout=10)
        self._popen.stderr.close()
