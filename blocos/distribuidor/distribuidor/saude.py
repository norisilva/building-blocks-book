"""Estado do processo, log e o servidor de /saude."""

import json
import os
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONTADORES = ("lidos", "confirmados", "publicados", "sem_destino", "rejeitados", "definitivos",
              "sem_assinante")


def registrar(nivel, mensagem, **campos):
    """Uma linha JSON por fato. Nunca recebe o conteúdo de data."""
    quando = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    linha = {"quando": quando, "nivel": nivel, "bloco": "distribuidor", "mensagem": mensagem}
    sys.stderr.write(json.dumps(linha | campos) + "\n")
    sys.stderr.flush()


class Saude:
    def __init__(self, versao):
        self._versao = versao
        self._trava = threading.Lock()
        self._pronto = False
        self._em_falha = False
        self._transporte = "ok"
        self._contadores = dict.fromkeys(CONTADORES, 0)

    def somar(self, contador, quantidade=1):
        with self._trava:
            self._contadores[contador] += quantidade

    def ficar_pronto(self):
        with self._trava:
            self._pronto = True

    def normalizar(self):
        with self._trava:
            self._em_falha = False
            self._transporte = "ok"

    def transporte_respondeu(self):
        with self._trava:
            self._transporte = "ok"

    def degradar(self, transporte_falhou):
        with self._trava:
            self._em_falha = True
            self._transporte = "indisponivel" if transporte_falhou else "ok"

    def retrato(self):
        with self._trava:
            return {
                "bloco": "distribuidor",
                "versao": self._versao,
                "estado": "ok" if self._pronto and not self._em_falha else "degradado",
                "pronto": self._pronto,
                "dependencias": {"transporte": self._transporte},
                "contadores": dict(self._contadores),
            }


class ServidorDeSaude(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    # No Windows, o reuso deixaria dois processos escutarem a mesma porta sem erro.
    allow_reuse_address = os.name != "nt"

    def __init__(self, endereco, saude):
        self.saude = saude
        super().__init__(endereco, _Tratador)

    def handle_error(self, request, client_address):
        registrar("aviso", "pedido http interrompido")


class _Tratador(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/saude":
            self._responder(200, "application/json", self.server.saude.retrato())
        else:
            self._responder(404, "application/problem+json", {
                "type": "urn:bloco:distribuidor:erro:nao-encontrado",
                "title": "Recurso inexistente", "status": 404,
                "detail": "Este processo só responde GET /saude."})

    def _responder(self, status, tipo, corpo):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *_):
        """O log do bloco é JSON; o da biblioteca não é."""
