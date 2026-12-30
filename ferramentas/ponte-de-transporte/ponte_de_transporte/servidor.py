"""Rotas HTTP do contrato do transporte, atendidas pelo provedor por trás da ponte."""
import json
import os
import re
import select
import socket
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import ceil
from urllib.parse import parse_qs, unquote, urlsplit

from . import NOME, VERSAO
from .filas import Indisponivel, NaoEncontrado
from .registro import registrar
from .validacao import Erro, decodificar, invalido, ler_recibos, numero, validar_evento

LIMITE_DO_CORPO = 256 * 1024
LIMITE_DO_EVENTO = 255 * 1024  # o provedor soma o atributo da posição ao tamanho do evento
LIMITE_DO_DESCARTE = 16 * 1024 * 1024
ESPERA_POR_VEZ = 1  # o provedor só aceita segundos inteiros; curta, para notar o leitor que saiu
PAUSA_DA_ESPERA = 0.1
PEDACO_DA_RESPOSTA = 64 * 1024
PADRAO_DE_NOME = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
TIPO_DE_ERRO = "urn:ferramenta:transporte-local:erro:"  # nome fixado pelo contrato
ASSINATURA = r"/v1/topicos/([^/]+)/assinaturas/([^/]+)"


def serializar(corpo):
    return b"" if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8")


class Servidor(ThreadingHTTPServer):
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, endereco, filas):
        super().__init__(endereco, Atendimento)
        self.filas = filas
        self.pronto = False
        self._publicadas = Counter()
        self._trava = threading.Lock()

    def contar_publicacao(self, topico):
        with self._trava:
            self._publicadas[topico] += 1

    def publicadas_por_topico(self):
        with self._trava:
            return dict(self._publicadas)

    def handle_error(self, request, client_address):
        registrar("aviso", "conexão interrompida", erro=type(sys.exc_info()[1]).__name__)


def codigo_da(falha):
    return str(falha) if isinstance(falha, Indisponivel) else None


class Atendimento(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1  # cabeçalho e corpo saem juntos
    timeout = 30  # conexão parada, sem pedido ou sem consumir a resposta
    prazo_do_corpo = 10  # total, para o corpo que chega aos poucos

    def atender(self):
        try:
            conteudo = self._ler_conteudo()
            status, resposta = self._despachar(conteudo)
            resposta = serializar(resposta)
        except Erro as erro:
            self._responder_erro(erro)
        except NaoEncontrado:
            self._responder_erro(Erro(404, "nao-encontrado", "assinatura ou posição inexistente"))
        except OSError:
            raise
        except Exception as falha:
            registrar("erro", "falha ao atender o pedido", erro=type(falha).__name__, detalhe=codigo_da(falha))
            self._responder_erro(Erro(500, "falha-interna", "o transporte não concluiu o pedido"))
        else:
            self._responder(status, resposta)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = atender

    def _ler_conteudo(self):
        tamanho = self.headers.get("Content-Length", "0")
        if not re.fullmatch(r"[0-9]{1,18}", tamanho) or "Transfer-Encoding" in self.headers:
            self.close_connection = True
            raise Erro(400, "corpo-malformado", "o pedido precisa de Content-Length válido")
        tamanho = int(tamanho)
        if tamanho > LIMITE_DO_CORPO:
            self._descartar(tamanho)
            raise Erro(413, "corpo-grande", "o corpo passa de 256 KiB")
        conteudo = b"".join(self._receber(tamanho))
        if len(conteudo) < tamanho:
            self.close_connection = True
            raise Erro(400, "corpo-malformado", "o corpo não chegou inteiro no prazo")
        return conteudo

    def _receber(self, tamanho):
        """Entrega o corpo em pedaços; para antes do fim se o envio acaba ou o prazo vence."""
        prazo = time.monotonic() + self.prazo_do_corpo
        try:
            while tamanho > 0 and (restante := prazo - time.monotonic()) > 0:
                self.connection.settimeout(restante)
                pedaco = self.rfile.read1(min(tamanho, 65536))
                if not pedaco:
                    return
                tamanho -= len(pedaco)
                yield pedaco
        except TimeoutError:
            return
        finally:
            self.connection.settimeout(self.timeout)

    def _descartar(self, tamanho):
        """Consome o corpo recusado; sem isso, quem envia recebe conexão cortada em vez do 413."""
        self.close_connection = True
        for _ in self._receber(min(tamanho, LIMITE_DO_DESCARTE)):
            pass

    def _despachar(self, conteudo):
        caminho = urlsplit(self.path).path
        metodos = [(metodo, acao, achado) for metodo, padrao, acao in ROTAS
                   if (achado := re.fullmatch(padrao, caminho))]
        if not metodos:
            raise Erro(404, "nao-encontrado", "rota inexistente")
        for metodo, acao, achado in metodos:
            if metodo == self.command:
                return acao(self, conteudo, *self._nomes(achado.groups()))
        raise Erro(405, "metodo-nao-permitido", "a rota não aceita este método")

    @staticmethod
    def _nomes(partes):
        nomes = [unquote(parte) for parte in partes]
        if not all(PADRAO_DE_NOME.fullmatch(nome) for nome in nomes[:2]):
            raise Erro(400, "nome-invalido", f"o nome deve seguir ^{PADRAO_DE_NOME.pattern}$")
        return nomes

    @staticmethod
    def _parametros(conteudo):
        corpo = decodificar(conteudo) if conteudo else {}
        if not isinstance(corpo, dict):
            raise invalido("o corpo", "um objeto")
        return corpo

    def publicar(self, conteudo, topico):
        if len(conteudo) > LIMITE_DO_EVENTO:
            raise Erro(413, "corpo-grande", "o evento passa de 255 KiB, o limite desta ponte")
        validar_evento(decodificar(conteudo))
        posicao, copias = self.server.filas.publicar(topico, conteudo.decode("utf-8"))
        self.server.contar_publicacao(topico)
        return 202, {"topico": topico, "posicao": posicao, "assinaturas": copias}

    def assinar(self, conteudo, topico, assinatura):
        corpo = self._parametros(conteudo)
        max_entregas = numero(corpo, "max_entregas", 5, 1, 100, int)
        visibilidade = ceil(numero(corpo, "visibilidade_segundos", 30, 0.1, 3600))
        criada = self.server.filas.assinar(topico, assinatura, max_entregas, visibilidade)
        return 201 if criada else 200, {"max_entregas": max_entregas, "visibilidade_segundos": visibilidade}

    def ler(self, conteudo, topico, assinatura):
        corpo = self._parametros(conteudo)
        maximo = numero(corpo, "max", 10, 1, 100, int)
        prazo = time.monotonic() + numero(corpo, "espera_segundos", 0, 0, 20)
        while True:
            if self._cliente_saiu():
                raise ConnectionAbortedError
            espera = ESPERA_POR_VEZ if prazo - time.monotonic() >= ESPERA_POR_VEZ else 0
            mensagens = self.server.filas.ler(topico, assinatura, maximo, espera)
            if mensagens and self._cliente_saiu():
                self._devolver(topico, assinatura, mensagens)
                raise ConnectionAbortedError
            restante = prazo - time.monotonic()
            if mensagens or restante <= 0:
                return 200, {"mensagens": mensagens}
            if not espera:
                time.sleep(min(PAUSA_DA_ESPERA, restante))

    def _devolver(self, topico, assinatura, mensagens):
        """O leitor saiu durante a espera: a mensagem volta já, embora a entrega continue contada."""
        recibos = [mensagem["recibo"] for mensagem in mensagens]
        self.server.filas.rejeitar(topico, assinatura, recibos, 0, False, "")

    def _cliente_saiu(self):
        """Leitor que desistiu não pode consumir entrega."""
        legivel, _, _ = select.select([self.connection], [], [], 0)
        return bool(legivel) and self.connection.recv(1, socket.MSG_PEEK) == b""

    def confirmar(self, conteudo, topico, assinatura):
        recibos = ler_recibos(self._parametros(conteudo))
        confirmados, desconhecidos = self.server.filas.confirmar(topico, assinatura, recibos)
        return 200, {"confirmados": confirmados, "desconhecidos": desconhecidos}

    def rejeitar(self, conteudo, topico, assinatura):
        corpo = self._parametros(conteudo)
        recibos = ler_recibos(corpo)
        atraso = ceil(numero(corpo, "atraso_segundos", 0, 0, 3600))
        definitivo, motivo = corpo.get("definitivo", False), corpo.get("motivo", "")
        if not isinstance(definitivo, bool):
            raise invalido("definitivo", "verdadeiro ou falso")
        if not isinstance(motivo, str) or len(motivo) > 200:
            raise invalido("motivo", "texto de até 200 caracteres")
        rejeitados, desconhecidos = self.server.filas.rejeitar(
            topico, assinatura, recibos, atraso, definitivo, motivo)
        return 200, {"rejeitados": rejeitados, "desconhecidos": desconhecidos}

    def listar_mortas(self, _, topico, assinatura):
        texto = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get("max", ["50"])[-1]
        maximo = int(texto) if re.fullmatch(r"[0-9]{1,4}", texto) else None
        maximo = numero({"max": maximo}, "max", 50, 1, 500, int)
        return 200, {"mortas": self.server.filas.mortas(topico, assinatura, maximo)}

    def reenviar(self, _, topico, assinatura, posicao):
        self.server.filas.reenviar(topico, assinatura, int(posicao))
        return 204, None

    def listar_topicos(self, _):
        publicadas = self.server.publicadas_por_topico()
        assinaturas = {topico: [] for topico in publicadas}
        for contagem in self.server.filas.contagens():
            assinaturas.setdefault(contagem.pop("topico"), []).append(contagem)
        return 200, {"topicos": [{"topico": topico, "mensagens": publicadas.get(topico, 0),
                                  "assinaturas": assinaturas[topico]} for topico in sorted(assinaturas)]}

    def saude(self, _):
        try:
            assinaturas, status, estado = self.server.filas.contagens(), 200, "ok"
            self.server.pronto = True
        except Indisponivel:
            assinaturas, status, estado = [], 503, "indisponivel"
        contadores = {"publicadas": sum(self.server.publicadas_por_topico().values()),
                      "mortas": sum(a["mortas"] for a in assinaturas)}
        return status, {"bloco": NOME, "versao": VERSAO, "estado": estado, "pronto": self.server.pronto,
                        "contadores": contadores, "assinaturas": assinaturas}

    def _responder(self, status, conteudo, tipo="application/json"):
        self.send_response(status)
        if conteudo:
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(conteudo)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        for inicio in range(0, len(conteudo), PEDACO_DA_RESPOSTA):
            self.wfile.write(conteudo[inicio:inicio + PEDACO_DA_RESPOSTA])
        self.wfile.flush()

    def _responder_erro(self, erro):
        problema = {"type": TIPO_DE_ERRO + erro.codigo, "title": erro.codigo.replace("-", " "),
                    "status": erro.status, "detail": erro.detalhe}
        self._responder(erro.status, serializar(problema), "application/problem+json")

    def send_error(self, code, message=None, explain=None):
        """Erro detectado pela biblioteca antes de chegar às rotas."""
        self.close_connection = True
        self._responder_erro(Erro(int(code), "pedido-invalido", "o pedido HTTP não pôde ser atendido"))

    def log_message(self, *_):
        """Pedido atendido não vira log; a biblioteca escreveria texto fora do formato JSON."""


ROTAS = (
    ("POST", r"/v1/topicos/([^/]+)/mensagens", Atendimento.publicar),
    ("PUT", ASSINATURA, Atendimento.assinar),
    ("POST", ASSINATURA + "/leituras", Atendimento.ler),
    ("POST", ASSINATURA + "/confirmacoes", Atendimento.confirmar),
    ("POST", ASSINATURA + "/rejeicoes", Atendimento.rejeitar),
    ("GET", ASSINATURA + "/mortas", Atendimento.listar_mortas),
    ("POST", ASSINATURA + "/mortas/([0-9]{1,18})/reenvio", Atendimento.reenviar),
    ("GET", "/v1/topicos", Atendimento.listar_topicos),
    ("GET", "/saude", Atendimento.saude),
)
