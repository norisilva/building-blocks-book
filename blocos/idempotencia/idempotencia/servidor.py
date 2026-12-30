"""As rotas HTTP do bloco, conforme contrato/openapi.json."""
import hashlib
import json
import math
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

from idempotencia.armazem import (
    CONCLUIDA, ArmazenamentoIndisponivel, DonoDiferente, JaConcluida, NaoEncontrada,
)
from idempotencia.registro_de_log import instante

LIMITE_DO_CORPO = 4096
LIMITE_DO_DESCARTE = 1_048_576
ROTA_DA_CHAVE = re.compile(r"/v1/chaves/([^/]*)(/conclusao)?")
CHAVE_VALIDA = re.compile(r"[A-Za-z0-9._:-]{1,200}")
# campo: (padrão, mínimo, máximo)
PRAZOS = {"reserva_segundos": (60, 0.1, 3600), "validade_segundos": (86400, 1, 2592000)}
TITULOS = {
    "chave-invalida": "Chave inválida",
    "corpo-malformado": "Pedido malformado",
    "prazo-invalido": "Prazo inválido",
    "dono-ausente": "Dono ausente",
    "nao-encontrada": "Não encontrada",
    "ja-concluida": "Chave já concluída",
    "dono-diferente": "Dono diferente",
    "armazenamento-indisponivel": "Armazenamento indisponível",
}


class ErroHttp(Exception):
    def __init__(self, status, codigo, detalhe):
        super().__init__(codigo)
        self.status, self.codigo, self.detalhe = status, codigo, detalhe


ERROS_DO_ARMAZEM = {
    NaoEncontrada: ErroHttp(404, "nao-encontrada", "A chave não existe ou venceu."),
    DonoDiferente: ErroHttp(409, "dono-diferente", "O dono informado não é o da reserva."),
    JaConcluida: ErroHttp(409, "ja-concluida", "A chave já está concluída."),
    ArmazenamentoIndisponivel: ErroHttp(503, "armazenamento-indisponivel", "O arquivo de chaves não abre."),
}


class Servidor(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(self, endereco, armazem, versao, registrar):
        self.armazem = armazem
        self.versao = versao
        self.registrar = registrar
        self._contadores = dict.fromkeys(("reservas", "repetidas", "conclusoes", "liberacoes"), 0)
        self._trava = threading.Lock()
        super().__init__(endereco, Rotas)

    def contar(self, contador):
        with self._trava:
            self._contadores[contador] += 1

    def contadores(self):
        with self._trava:
            return dict(self._contadores)

    def handle_error(self, request, client_address):
        self.registrar("erro", "falha ao atender pedido", erro=type(sys.exc_info()[1]).__name__)


class Rotas(BaseHTTPRequestHandler):
    server: Servidor
    timeout = 30

    def do_GET(self):
        self._atender(self._consultar)

    def do_PUT(self):
        self._atender(self._reservar)

    def do_POST(self):
        self._atender(self._concluir, sufixo="/conclusao")

    def do_DELETE(self):
        self._atender(self._liberar)

    def _atender(self, operacao, sufixo=None):
        caminho, _, self._consulta = self.path.partition("?")
        try:
            corpo = self._ler_corpo()
            if caminho == "/saude" and self.command == "GET":
                return self._saude()
            rota = ROTA_DA_CHAVE.fullmatch(caminho)
            if not rota or rota[2] != sufixo:
                raise ErroHttp(404, "nao-encontrada", "Rota inexistente.")
            chave = unquote(rota[1])
            if not CHAVE_VALIDA.fullmatch(chave):
                raise ErroHttp(400, "chave-invalida", "Chave fora do formato.")
            operacao(chave, corpo)
        except ErroHttp as erro:
            self._responder_erro(erro)
        except tuple(ERROS_DO_ARMAZEM) as erro:
            self._responder_erro(ERROS_DO_ARMAZEM[type(erro)])

    def _reservar(self, chave, corpo):
        reserva = self.server.armazem.reservar(chave, **interpretar_prazos(interpretar_json(corpo, padrao={})))
        registro = reserva.registro
        estado = descrever(registro)
        if reserva.nova:
            self._anotar("reservas", "chave reservada", chave)
            self._responder(201, {**estado, "dono": registro.dono})
        elif registro.estado == CONCLUIDA:
            self._anotar("repetidas", "chave ja concluida", chave)
            self._responder(200, estado)
        else:
            self._anotar("repetidas", "chave em andamento", chave)
            espera = max(1, math.ceil(reserva.restante_segundos))
            self._responder(409, estado, {"Retry-After": str(espera)})

    def _concluir(self, chave, corpo):
        dono = interpretar_dono(interpretar_json(corpo, padrao={}))
        if self.server.armazem.concluir(chave, dono):
            self._anotar("conclusoes", "chave concluida", chave)
        self._responder(204)

    def _liberar(self, chave, _corpo):
        dono = parse_qs(self._consulta).get("dono", [None])[0]
        if self.server.armazem.liberar(chave, exigir_dono(dono)):
            self._anotar("liberacoes", "chave liberada", chave)
        self._responder(204)

    def _consultar(self, chave, _corpo):
        self._responder(200, descrever(self.server.armazem.consultar(chave)))

    def _saude(self):
        try:
            self.server.armazem.verificar()
            status, estado = 200, "ok"
        except ArmazenamentoIndisponivel:
            status, estado = 503, "indisponivel"
        # O servidor só existe depois de o armazenamento ser aberto: quem responde já está pronto.
        self._responder(status, {
            "bloco": "idempotencia", "versao": self.server.versao, "estado": estado, "pronto": True,
            "dependencias": {}, "contadores": self.server.contadores(),
        })

    def _ler_corpo(self):
        tamanho = self.headers.get("Content-Length", "0")
        if "Transfer-Encoding" in self.headers or not re.fullmatch(r"[0-9]{1,18}", tamanho):
            raise ErroHttp(400, "corpo-malformado", "O corpo precisa de Content-Length válido.")
        tamanho = int(tamanho)
        if tamanho > LIMITE_DO_CORPO:
            # Sem ler o que chegou, fechar a conexão poderia apagar a resposta antes de o cliente a ler.
            self.rfile.read(min(tamanho, LIMITE_DO_DESCARTE))
            raise ErroHttp(413, "corpo-malformado", "Corpo maior que o limite.")
        corpo = self.rfile.read(tamanho)
        if len(corpo) < tamanho:
            raise ErroHttp(400, "corpo-malformado", "O corpo chegou menor que o Content-Length.")
        return corpo

    def _anotar(self, contador, mensagem, chave):
        self.server.contar(contador)
        resumo = hashlib.sha256(chave.encode()).hexdigest()[:12]
        self.server.registrar("info", mensagem, chave_resumo=resumo)

    def _responder_erro(self, erro):
        if erro.status >= 500:
            self.server.registrar("erro", erro.codigo)
        problema = {
            "type": f"urn:bloco:idempotencia:erro:{erro.codigo}", "title": TITULOS[erro.codigo],
            "status": erro.status, "detail": erro.detalhe,
        }
        self._responder(erro.status, problema, tipo="application/problem+json")

    def _responder(self, status, conteudo=None, cabecalhos=None, tipo="application/json"):
        corpo = b"" if conteudo is None else json.dumps(conteudo, ensure_ascii=False).encode()
        self.send_response(status)
        for nome, valor in (cabecalhos or {}).items():
            self.send_header(nome, valor)
        if status != 204:
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def send_error(self, code, message=None, explain=None):
        """Pedido que a biblioteca recusa antes das rotas também responde no formato do contrato."""
        self._responder_erro(ErroHttp(int(code), "corpo-malformado", "Pedido HTTP não aceito."))

    def log_message(self, format, *args):
        """O log padrão da biblioteca traria a chave, que está na URL."""


def descrever(registro):
    # Arredonda para cima: no instante informado, a chave já venceu.
    return {"estado": registro.estado, "expira_em": instante(math.ceil(registro.expira_em))}


def interpretar_json(corpo, padrao):
    if not corpo:
        return padrao
    try:
        return json.loads(corpo)
    except (ValueError, RecursionError):
        raise ErroHttp(400, "corpo-malformado", "O corpo não é JSON válido.") from None


def interpretar_prazos(pedido):
    if not isinstance(pedido, dict) or not pedido.keys() <= PRAZOS.keys():
        raise ErroHttp(422, "prazo-invalido", "O corpo aceita só reserva_segundos e validade_segundos.")
    prazos = {}
    for campo, (padrao, minimo, maximo) in PRAZOS.items():
        valor = pedido.get(campo, padrao)
        if type(valor) not in (int, float) or not minimo <= valor <= maximo:
            raise ErroHttp(422, "prazo-invalido", f"{campo} precisa ser número entre {minimo} e {maximo}.")
        prazos[campo] = valor
    return prazos


def interpretar_dono(pedido):
    dono = exigir_dono(pedido.get("dono") if isinstance(pedido, dict) else None)
    if len(pedido) > 1:
        raise ErroHttp(422, "corpo-malformado", "O corpo aceita só dono.")
    return dono


def exigir_dono(dono):
    if not isinstance(dono, str) or not dono:
        raise ErroHttp(422, "dono-ausente", "Informe o dono recebido na reserva.")
    return dono
