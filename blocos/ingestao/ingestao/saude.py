"""Estado do processo e a rota /saude."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONTADORES = ("lidos", "confirmados", "entregues", "publicados", "rejeitados", "definitivos",
              "sem_assinante", "duplicados")


class Estado:
    def __init__(self, versao, dependencias):
        self._versao = versao
        self._trava = threading.Lock()
        self._pronto = False
        self._pausado = False
        self._dependencias = dict.fromkeys(dependencias, "ok")
        self._contadores = dict.fromkeys(CONTADORES, 0)

    def contar(self, nome, quantidade=1):
        with self._trava:
            self._contadores[nome] += quantidade

    def ficar_pronto(self):
        with self._trava:
            self._pronto = True

    def pausar(self, pausado):
        with self._trava:
            self._pausado = pausado

    def dependencia(self, nome, disponivel):
        with self._trava:
            self._dependencias[nome] = "ok" if disponivel else "indisponivel"

    def retrato(self):
        with self._trava:
            saudavel = self._pronto and not self._pausado and "indisponivel" not in self._dependencias.values()
            return {
                "bloco": "ingestao",
                "versao": self._versao,
                "estado": "ok" if saudavel else "degradado",
                "pronto": self._pronto,
                "dependencias": dict(self._dependencias),
                "contadores": dict(self._contadores),
            }


class ServidorDeSaude(ThreadingHTTPServer):
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(self, endereco, estado):
        self.estado = estado
        super().__init__(endereco, _Tratador)

    def handle_error(self, request, client_address):
        """Conexão derrubada pelo cliente não vira texto solto no stderr."""


class _Tratador(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/saude":
            self._responder(200, "application/json", self.server.estado.retrato())
        else:
            self._responder(404, "application/problem+json", {
                "type": "urn:bloco:ingestao:erro:nao-encontrado", "title": "Recurso inexistente",
                "status": 404, "detail": "Este processo só atende GET /saude."})

    def _responder(self, status, tipo, corpo):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *_):
        """O log do bloco é JSON; o da biblioteca fica desligado."""
