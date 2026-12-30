"""Intermediário entre a ponte e o emulador, para provocar falhas sem tocar no emulador."""
import http.client
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs


class Desvio(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Repasse)
        self.fora = False  # corta toda conexão, como um emulador parado
        self.com_erro = set()  # operações do provedor que respondem 503
        self.segurar_leitura = 0  # segundos até a próxima leitura chegar ao emulador, como uma espera longa
        self.endereco = f"http://127.0.0.1:{self.server_address[1]}"
        self._linha = threading.Thread(target=self.serve_forever, daemon=True)
        self._linha.start()

    def encerrar(self):
        self.shutdown()
        self.server_close()
        self._linha.join(5)

    def handle_error(self, request, client_address):
        """Conexão cortada pela outra ponta é parte do teste."""


class Repasse(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1

    def do_POST(self):
        corpo = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.server.fora:
            self.close_connection = True
        elif self._operacao(corpo) in self.server.com_erro:
            self._responder(503, [], b"")
        else:
            if self._operacao(corpo) == "ReceiveMessage":
                segundos, self.server.segurar_leitura = self.server.segurar_leitura, 0
                time.sleep(segundos)
            self._responder(*self._repassar(corpo))

    def _operacao(self, corpo):
        alvo = self.headers.get("X-Amz-Target", "")
        return alvo.split(".")[-1] or parse_qs(corpo.decode("utf-8")).get("Action", [""])[0]

    def _repassar(self, corpo):
        conexao = http.client.HTTPConnection("127.0.0.1", 4566, timeout=30)
        try:
            conexao.request("POST", self.path, corpo, dict(self.headers))
            resposta = conexao.getresponse()
            return resposta.status, resposta.getheaders(), resposta.read()
        finally:
            conexao.close()

    def _responder(self, status, cabecalhos, corpo):
        self.send_response_only(status)
        for nome, valor in cabecalhos:
            if nome.lower() not in ("content-length", "transfer-encoding", "connection"):
                self.send_header(nome, valor)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)
        self.wfile.flush()

    def log_message(self, *_):
        pass
