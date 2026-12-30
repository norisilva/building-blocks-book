"""Rotas HTTP do contrato do transporte."""
import json
import os
import re
import select
import socket
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import NOME, VERSAO
from .armazem import NaoEncontrado, instante

LIMITE_DO_CORPO = 256 * 1024
LIMITE_DO_DESCARTE = 16 * 1024 * 1024
LIMITE_DE_NIVEIS = 100  # bem abaixo do limite de recursão do Python, na escrita e na leitura
PAUSA_DA_ESPERA = 0.05
PEDACO_DA_RESPOSTA = 64 * 1024  # em pedaços, a queda do leitor aparece durante o envio
PADRAO_DE_NOME = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
ATRIBUTOS_OBRIGATORIOS = ("specversion", "id", "source", "type")
ATRIBUTOS_DE_TEXTO = ("subject", "datacontenttype", "correlacao", "traceparent", "origemtopico", "origemid")
ATRIBUTOS_DE_DATA = ("time", "recebidoem")
PADRAO_DE_DATA = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})[Tt]([0-9]{2}:[0-9]{2}):([0-5][0-9]|60)([.][0-9]+)?"
                            r"([Zz]|[+-]([01][0-9]|2[0-3]):[0-5][0-9])")
ASSINATURA = r"/v1/topicos/([^/]+)/assinaturas/([^/]+)"


class Erro(Exception):
    def __init__(self, status, codigo, detalhe):
        super().__init__(detalhe)
        self.status, self.codigo, self.detalhe = status, codigo, detalhe


def registrar(nivel, mensagem, **campos):
    linha = {"quando": instante(time.time()), "nivel": nivel, "bloco": NOME, "mensagem": mensagem, **campos}
    sys.stderr.write(json.dumps(linha) + "\n")
    sys.stderr.flush()


def invalido(campo, regra):
    return Erro(422, "parametro-invalido", f"{campo} deve ser {regra}")


def numero(corpo, campo, padrao, minimo, maximo, tipos=(int, float)):
    valor = corpo.get(campo, padrao)
    if isinstance(valor, bool) or not isinstance(valor, tipos) or not minimo <= valor <= maximo:
        especie = "inteiro" if tipos is int else "número"
        raise invalido(campo, f"{especie} entre {minimo} e {maximo}")
    return valor


def ler_recibos(corpo):
    recibos = corpo.get("recibos")
    if not isinstance(recibos, list) or not 1 <= len(recibos) <= 100 \
            or not all(isinstance(recibo, str) for recibo in recibos):
        raise invalido("recibos", "lista de 1 a 100 textos")
    return list(dict.fromkeys(recibos))


def passa_do_limite_de_niveis(valor):
    nivel = [valor]
    for _ in range(LIMITE_DE_NIVEIS):
        nivel = [filho for item in nivel if isinstance(item, (dict, list))
                 for filho in (item.values() if isinstance(item, dict) else item)]
    return any(isinstance(item, (dict, list)) for item in nivel)


def decodificar(conteudo):
    """Aceita só JSON que pode ser gravado e devolvido em UTF-8 sem perda."""
    try:
        valor = json.loads(conteudo.decode("utf-8"))
        json.dumps(valor, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise Erro(400, "corpo-malformado", "o corpo não é JSON válido em UTF-8") from None
    if passa_do_limite_de_niveis(valor):
        raise Erro(400, "corpo-malformado", f"o corpo passa de {LIMITE_DE_NIVEIS} níveis de aninhamento")
    return valor


def data_valida(valor):
    achado = PADRAO_DE_DATA.fullmatch(valor) if isinstance(valor, str) else None
    try:
        return bool(achado and datetime.fromisoformat(f"{achado[1]}T{achado[2]}"))
    except ValueError:
        return False


def inteiro_valido(valor):
    """Como no JSON Schema, 2.0 também é inteiro."""
    return not isinstance(valor, bool) and (isinstance(valor, int) or isinstance(valor, float) and valor.is_integer())


REGRAS_OPCIONAIS = {**dict.fromkeys(ATRIBUTOS_DE_TEXTO, lambda valor: isinstance(valor, str)),
                    **dict.fromkeys(ATRIBUTOS_DE_DATA, data_valida),
                    "entregas": inteiro_valido}


def serializar(corpo):
    return b"" if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8")


def validar_evento(evento):
    if not isinstance(evento, dict):
        raise Erro(400, "evento-invalido", "o evento deve ser um objeto")
    for atributo in ATRIBUTOS_OBRIGATORIOS:
        if not isinstance(evento.get(atributo), str) or not evento[atributo]:
            raise Erro(400, "evento-invalido", f"atributo obrigatório ausente ou inválido: {atributo}")
    if evento["specversion"] != "1.0":
        raise Erro(400, "evento-invalido", "specversion deve ser 1.0")
    for atributo, aceita in REGRAS_OPCIONAIS.items():
        if atributo in evento and not aceita(evento[atributo]):
            raise Erro(400, "evento-invalido", f"atributo opcional com tipo ou formato inválido: {atributo}")


class Servidor(ThreadingHTTPServer):
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, endereco, armazem):
        super().__init__(endereco, Atendimento)
        self.armazem = armazem
        self.publicadas = 0
        self._trava = threading.Lock()

    def contar_publicacao(self):
        with self._trava:
            self.publicadas += 1

    def handle_error(self, request, client_address):
        registrar("aviso", "conexão interrompida", erro=type(sys.exc_info()[1]).__name__)


class Atendimento(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1  # cabeçalho e corpo saem juntos
    timeout = 30  # conexão parada, sem pedido ou sem consumir a resposta
    prazo_do_corpo = 10  # total, para o corpo que chega aos poucos

    def atender(self):
        self.desfazer = None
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
            registrar("erro", "falha ao atender o pedido", erro=type(falha).__name__)
            self._desfazer_leitura()
            self._responder_erro(Erro(500, "falha-interna", "o transporte não concluiu o pedido"))
        else:
            self._responder_ou_desfazer(status, resposta)

    def _responder_ou_desfazer(self, status, resposta):
        try:
            self._responder(status, resposta)
        except OSError:
            self._desfazer_leitura()
            raise

    def _desfazer_leitura(self):
        if self.desfazer:
            try:
                self.desfazer()
            except sqlite3.Error as falha:
                registrar("erro", "leitura não desfeita", erro=type(falha).__name__)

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
        evento = decodificar(conteudo)
        validar_evento(evento)
        posicao, copias = self.server.armazem.publicar(topico, evento)
        self.server.contar_publicacao()
        return 202, {"topico": topico, "posicao": posicao, "assinaturas": copias}

    def assinar(self, conteudo, topico, assinatura):
        corpo = self._parametros(conteudo)
        max_entregas = numero(corpo, "max_entregas", 5, 1, 100, int)
        visibilidade = numero(corpo, "visibilidade_segundos", 30, 0.1, 3600)
        criada = self.server.armazem.assinar(topico, assinatura, max_entregas, visibilidade)
        return 201 if criada else 200, {"max_entregas": max_entregas, "visibilidade_segundos": visibilidade}

    def ler(self, conteudo, topico, assinatura):
        corpo = self._parametros(conteudo)
        maximo = numero(corpo, "max", 10, 1, 100, int)
        prazo = time.monotonic() + numero(corpo, "espera_segundos", 0, 0, 20)
        while True:
            if self._cliente_saiu():
                raise ConnectionAbortedError
            mensagens = self.server.armazem.ler(topico, assinatura, maximo)
            restante = prazo - time.monotonic()
            if mensagens or restante <= 0:
                recibos = [mensagem["recibo"] for mensagem in mensagens]
                self.desfazer = lambda: self.server.armazem.desfazer_leitura(topico, assinatura, recibos)
                return 200, {"mensagens": mensagens}
            time.sleep(min(PAUSA_DA_ESPERA, restante))

    def _cliente_saiu(self):
        """Leitor que desistiu não pode consumir entrega."""
        legivel, _, _ = select.select([self.connection], [], [], 0)
        return bool(legivel) and self.connection.recv(1, socket.MSG_PEEK) == b""

    def confirmar(self, conteudo, topico, assinatura):
        recibos = ler_recibos(self._parametros(conteudo))
        confirmados, desconhecidos = self.server.armazem.confirmar(topico, assinatura, recibos)
        return 200, {"confirmados": confirmados, "desconhecidos": desconhecidos}

    def rejeitar(self, conteudo, topico, assinatura):
        corpo = self._parametros(conteudo)
        recibos = ler_recibos(corpo)
        atraso = numero(corpo, "atraso_segundos", 0, 0, 3600)
        definitivo, motivo = corpo.get("definitivo", False), corpo.get("motivo", "")
        if not isinstance(definitivo, bool):
            raise invalido("definitivo", "verdadeiro ou falso")
        if not isinstance(motivo, str) or len(motivo) > 200:
            raise invalido("motivo", "texto de até 200 caracteres")
        rejeitados, desconhecidos = self.server.armazem.rejeitar(
            topico, assinatura, recibos, atraso, definitivo, motivo)
        return 200, {"rejeitados": rejeitados, "desconhecidos": desconhecidos}

    def listar_mortas(self, _, topico, assinatura):
        texto = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get("max", ["50"])[-1]
        maximo = int(texto) if re.fullmatch(r"[0-9]{1,4}", texto) else None
        maximo = numero({"max": maximo}, "max", 50, 1, 500, int)
        return 200, {"mortas": self.server.armazem.mortas(topico, assinatura, maximo)}

    def reenviar(self, _, topico, assinatura, posicao):
        self.server.armazem.reenviar(topico, assinatura, int(posicao))
        return 204, None

    def listar_topicos(self, _):
        mensagens = self.server.armazem.mensagens_por_topico()
        assinaturas = {topico: [] for topico in mensagens}
        for contagem in self.server.armazem.contagens():
            assinaturas.setdefault(contagem.pop("topico"), []).append(contagem)
        return 200, {"topicos": [{"topico": topico, "mensagens": mensagens.get(topico, 0),
                                  "assinaturas": assinaturas[topico]} for topico in sorted(assinaturas)]}

    def saude(self, _):
        try:
            self.server.armazem.conferir_escrita()
            assinaturas, status, estado = self.server.armazem.contagens(), 200, "ok"
        except sqlite3.Error:
            assinaturas, status, estado = [], 503, "indisponivel"
        contadores = {"publicadas": self.server.publicadas, "mortas": sum(a["mortas"] for a in assinaturas)}
        return status, {"bloco": NOME, "versao": VERSAO, "estado": estado, "pronto": True,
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
        problema = {"type": f"urn:ferramenta:{NOME}:erro:{erro.codigo}", "title": erro.codigo.replace("-", " "),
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
