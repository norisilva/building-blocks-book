"""Produto mínimo dos testes de executar/. Não faz parte do desafio."""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from produto.decisao import RESPOSTA


class Rotas(BaseHTTPRequestHandler):
    def do_GET(self):
        self.responder({"bloco": "produto", "estado": "ok", "pronto": True})

    def do_POST(self):
        evento = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.responder(evento["data"] | RESPOSTA)

    def responder(self, corpo):
        conteudo = json.dumps(corpo).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(conteudo)))
        self.end_headers()
        self.wfile.write(conteudo)

    def log_message(self, *_):
        pass


servidor = ThreadingHTTPServer(("127.0.0.1", int(os.environ["PRODUTO_PORTA"])), Rotas)
print(json.dumps({"nivel": "aviso", "bloco": "produto", "mensagem": "produto minimo"}), file=sys.stderr, flush=True)
print(json.dumps({"mensagem": "escutando", "porta": servidor.server_port}), file=sys.stderr, flush=True)
servidor.serve_forever()
