"""Produto de exemplo: responde 200 em /saude e aceita todo evento recebido em /v1/eventos."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Produto(BaseHTTPRequestHandler):
    def do_GET(self):
        self._responder({"estado": "ok"})

    def do_POST(self):
        evento = self.rfile.read(int(self.headers["Content-Length"]))
        print(evento.decode("utf-8"), flush=True)
        self._responder({"resultado": "aceito"})

    def _responder(self, corpo):
        dados = json.dumps(corpo).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *_):
        """A saída fica só com os eventos recebidos."""


if __name__ == "__main__":
    porta = int(os.environ.get("PRODUTO_PORTA", "8200"))
    try:
        ThreadingHTTPServer(("127.0.0.1", porta), Produto).serve_forever()
    except KeyboardInterrupt:
        pass
