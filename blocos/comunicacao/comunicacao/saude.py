"""Servidor HTTP que só responde GET /saude."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .registro import BLOCO


class ServidorSaude(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, endereco, versao, situacao):
        self.identidade = {"bloco": BLOCO, "versao": versao}
        self.situacao = situacao
        super().__init__(endereco, _Tratador)

    def handle_error(self, request, client_address):
        """Cliente que desconecta no meio não vira texto solto no stderr."""


class _Tratador(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/saude":
            self._responder(200, "application/json", {**self.server.identidade, **self.server.situacao()})
        else:
            self._responder(404, "application/problem+json", {
                "type": f"urn:bloco:{BLOCO}:erro:nao-encontrado", "title": "Não encontrado",
                "status": 404, "detail": "Este processo só responde GET /saude."})

    def _responder(self, status, tipo, corpo):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *_):
        """O log do bloco é o do módulo registro."""
