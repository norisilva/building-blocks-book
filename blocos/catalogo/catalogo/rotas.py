"""Rotas HTTP do catálogo, sobre o núcleo."""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from catalogo.bloco import NOME, registrar, versao
from catalogo.descritores import BlocoInexistente, ContratoIndisponivel


class Problema(Exception):
    def __init__(self, status, codigo, titulo, detalhe):
        super().__init__(titulo)
        self.status = status
        self.corpo = {"type": f"urn:bloco:{NOME}:erro:{codigo}", "title": titulo, "status": status, "detail": detalhe}


class Servidor(ThreadingHTTPServer):
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(self, endereco, catalogo):
        super().__init__(endereco, Rotas)
        self.catalogo = catalogo
        self.versao = versao()
        self.consultas = 0
        self._trava = threading.Lock()

    def contar_consulta(self):
        with self._trava:
            self.consultas += 1

    def handle_error(self, request, client_address):
        registrar("erro", "falha ao atender uma conexão", erro=sys.exc_info()[0].__name__)


class Rotas(BaseHTTPRequestHandler):
    timeout = 30

    def do_GET(self):
        try:
            status, corpo = self._atender()
        except Problema as problema:
            self._responder_problema(problema)
        except Exception as erro:
            registrar("erro", "falha interna ao atender um pedido", erro=type(erro).__name__)
            self._responder_problema(Problema(500, "falha-interna", "Falha interna", "O tipo do erro está no log."))
        else:
            self._responder(status, corpo)

    def _atender(self):
        try:
            endereco = urlsplit(self.path)
        except ValueError:
            raise Problema(400, "pedido-invalido", "Pedido HTTP inválido", "O endereço não pôde ser lido.") from None
        partes = [unquote(parte) for parte in endereco.path.split("/")[1:]]
        if partes == ["saude"]:
            return self._saude()
        self.server.contar_consulta()
        try:
            match partes:
                case ["v1", "blocos"]:
                    return 200, self._buscar(parse_qs(endereco.query, keep_blank_values=True))
                case ["v1", "blocos", nome]:
                    return 200, self.server.catalogo.descrever(nome)
                case ["v1", "blocos", nome, "contratos", contrato]:
                    return 200, self.server.catalogo.contrato(nome, contrato)
        except BlocoInexistente:
            raise Problema(404, "bloco-inexistente", "Bloco inexistente", "Veja os nomes em /v1/blocos.") from None
        except ContratoIndisponivel:
            raise Problema(404, "contrato-indisponivel", "Contrato não declarado ou ilegível",
                           "Veja os contratos declarados no descritor do bloco.") from None
        raise Problema(404, "rota-inexistente", "Rota inexistente", "Veja as rotas em contrato/openapi.json.")

    def _buscar(self, consulta):
        catalogo = self.server.catalogo
        forma = consulta.get("forma", [None])[0]
        if forma is not None and forma not in catalogo.formas:
            raise Problema(422, "forma-invalida", "Forma fora da lista aceita",
                           "Aceitas: " + ", ".join(catalogo.formas) + ".")
        return {"blocos": catalogo.buscar(consulta.get("busca", [""])[0], forma)}

    def _saude(self):
        catalogo = self.server.catalogo
        if not len(catalogo):
            estado = "indisponivel"
        else:
            estado = "degradado" if catalogo.recusados else "ok"
        return 503 if estado == "indisponivel" else 200, {
            "bloco": NOME,
            "versao": self.server.versao,
            "estado": estado,
            "pronto": True,
            "dependencias": {},
            "contadores": {"consultas": self.server.consultas},
            "recusados": catalogo.recusados,
        }

    def send_error(self, code, message=None, explain=None):
        """Troca a página HTML da biblioteca pelo formato de erro do bloco."""
        if code == 501:  # a biblioteca responde 501 a todo método sem do_<METODO>
            problema = Problema(405, "metodo-nao-aceito", "Método não aceito", "O catálogo só atende GET.")
        else:
            problema = Problema(int(code), "pedido-invalido", "Pedido HTTP inválido", "O pedido não pôde ser lido.")
        self.close_connection = True
        self._responder_problema(problema)

    def _responder_problema(self, problema):
        self._responder(problema.status, problema.corpo, "application/problem+json")

    def _responder(self, status, corpo, tipo="application/json"):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        if status == 405:
            self.send_header("Allow", "GET")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(dados)

    def log_message(self, format, *args):
        """O log de acesso da biblioteca não é JSON; o stderr do bloco só traz JSON."""
