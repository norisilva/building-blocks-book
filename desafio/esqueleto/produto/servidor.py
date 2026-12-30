"""Liga a função decidir ao mundo: recebe o evento por HTTP e devolve a decisão."""
import copy
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from produto.decisao import Decisao

VERSAO = "1.0.0"
LIMITE_DO_CORPO = 1_048_576
LIMITE_DO_DESCARTE = 8 * LIMITE_DO_CORPO
LIMITE_DO_MOTIVO = 200
CAMPOS_DO_PEDIDO = {"identificador", "valor_centavos", "canal_origem", "contato"}
CAMPOS_DO_CONTATO = {"email", "telefone"}
TITULOS = {
    "corpo-malformado": "Corpo malformado",
    "corpo-grande": "Corpo acima do limite",
    "rota-inexistente": "Rota inexistente",
    "evento-invalido": "Evento inválido",
    "regra-nao-escrita": "Regra não escrita",
    "decisao-invalida": "Decisão inválida",
    "falha-interna": "Falha interna",
}


class ErroHttp(Exception):
    def __init__(self, status, codigo, detalhe):
        super().__init__(codigo)
        self.status, self.codigo, self.detalhe = status, codigo, detalhe


class Servidor(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    # No Windows, o reuso deixaria dois processos na mesma porta sem erro.
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, endereco, decidir, registrar):
        self.decidir = decidir
        self.registrar = registrar
        super().__init__(endereco, Rotas)

    def handle_error(self, request, client_address):
        self.registrar("erro", "falha ao atender pedido", erro=type(sys.exc_info()[1]).__name__)


class Rotas(BaseHTTPRequestHandler):
    server: Servidor
    timeout = 30

    def do_GET(self):
        self._atender({"/saude": lambda corpo: saude()})

    def do_POST(self):
        self._atender({"/v1/eventos": self._analisar})

    def _atender(self, rotas):
        try:
            corpo = self._ler_corpo()
            operacao = rotas.get(self.path.partition("?")[0])
            if operacao is None:
                raise ErroHttp(404, "rota-inexistente", "Este processo atende POST /v1/eventos e GET /saude.")
            status, tipo, resposta = 200, "application/json", operacao(corpo)
        except ErroHttp as erro:
            status, tipo = erro.status, "application/problem+json"
            resposta = {
                "type": f"urn:produto:erro:{erro.codigo}", "title": TITULOS[erro.codigo],
                "status": erro.status, "detail": erro.detalhe,
            }
        self._responder(status, tipo, resposta)

    def _analisar(self, corpo):
        evento = interpretar_evento(corpo)
        try:
            return analisar(evento["data"], self.server.decidir)
        except ErroHttp as erro:
            self._registrar_falha(evento, erro.codigo)
            raise
        except NotImplementedError as erro:
            self._registrar_falha(evento, "regra-nao-escrita")
            raise ErroHttp(500, "regra-nao-escrita", str(erro)) from None
        except Exception as erro:
            # Só o tipo: o texto da exceção pode trazer dado do pedido.
            self._registrar_falha(evento, type(erro).__name__)
            raise ErroHttp(500, "falha-interna", "A função decidir lançou uma exceção.") from None

    def _registrar_falha(self, evento, erro):
        self.server.registrar(
            "erro", "a decisao falhou", erro=erro,
            evento_id=evento["id"], correlacao=evento.get("correlacao"),
        )

    def _ler_corpo(self):
        texto = self.headers.get("Content-Length", "0")
        if not (texto.isascii() and texto.isdigit()):
            raise ErroHttp(400, "corpo-malformado", "Content-Length precisa ser inteiro.")
        tamanho = int(texto)
        if tamanho > LIMITE_DO_CORPO:
            # Sem ler o que chegou, o Windows derruba a conexão antes da resposta.
            self.rfile.read(min(tamanho, LIMITE_DO_DESCARTE))
            raise ErroHttp(413, "corpo-grande", f"O limite é de {LIMITE_DO_CORPO} bytes.")
        return self.rfile.read(tamanho)

    def _responder(self, status, tipo, resposta):
        corpo = json.dumps(resposta).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *argumentos):
        """Silencia o log por pedido da biblioteca padrão, que não é JSON."""


def saude():
    return {"bloco": "produto", "versao": VERSAO, "estado": "ok", "pronto": True,
            "dependencias": {}, "contadores": {}}


def analisar(pedido, decidir):
    """Devolve o data de exemplo.analise.decidida.v1."""
    decisao = decidir(copy.deepcopy(pedido))
    if not decisao_valida(decisao):
        raise ErroHttp(500, "decisao-invalida", "decidir precisa devolver Decisao, com aceito booleano "
                       f"e motivo de 1 a {LIMITE_DO_MOTIVO} caracteres.")
    return {**pedido, "decisao": "aceito" if decisao.aceito else "recusado", "motivo": decisao.motivo}


def decisao_valida(decisao):
    return (
        isinstance(decisao, Decisao) and isinstance(decisao.aceito, bool)
        and isinstance(decisao.motivo, str) and 1 <= len(decisao.motivo) <= LIMITE_DO_MOTIVO
    )


def interpretar_evento(corpo):
    try:
        evento = json.loads(corpo)
    except (ValueError, RecursionError):
        raise ErroHttp(400, "corpo-malformado", "O corpo não é JSON válido.") from None
    if not envelope_valido(evento):
        raise ErroHttp(422, "evento-invalido", "O corpo não é um evento CloudEvents 1.0.")
    if not pedido_valido(evento.get("data")):
        raise ErroHttp(422, "evento-invalido", "data não segue o esquema exemplo.analise.solicitada.v1.")
    return evento


def envelope_valido(evento):
    return (
        isinstance(evento, dict) and evento.get("specversion") == "1.0"
        and all(texto_preenchido(evento.get(campo)) for campo in ("id", "source", "type"))
    )


def pedido_valido(pedido):
    """Confere docs/eventos/exemplo.analise.solicitada.v1.schema.json."""
    return (
        isinstance(pedido, dict) and pedido.keys() == CAMPOS_DO_PEDIDO
        and texto_preenchido(pedido["identificador"]) and texto_preenchido(pedido["canal_origem"])
        and type(pedido["valor_centavos"]) is int and pedido["valor_centavos"] >= 0
        and contato_valido(pedido["contato"])
    )


def contato_valido(contato):
    return (
        isinstance(contato, dict) and contato.keys() == CAMPOS_DO_CONTATO
        and all(valor is None or isinstance(valor, str) for valor in contato.values())
    )


def texto_preenchido(valor):
    return isinstance(valor, str) and valor != ""
