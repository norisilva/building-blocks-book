"""Uma chamada HTTP com corpo JSON e prazo que resposta em gotas não estica, sem proxy e sem seguir redirecionamento."""
import io
import json
import time
from http.client import HTTPConnection, HTTPException, HTTPResponse, HTTPSConnection
from urllib.parse import urlsplit


class SemResposta(Exception):
    """Conexão recusada, interrompida ou fim do prazo."""


class _LeituraComLimite(io.RawIOBase):
    """O prazo do socket vale por operação; aqui ele encolhe a cada leitura até o limite."""

    def __init__(self, sock, limite):
        self._sock = sock
        self._arquivo = sock.makefile("rb", buffering=0)
        self._limite = limite

    def readable(self):
        return True

    def readinto(self, destino):
        restante = self._limite - time.monotonic()
        if restante <= 0:
            raise TimeoutError
        self._sock.settimeout(restante)
        return self._arquivo.readinto(destino)

    def close(self):
        self._arquivo.close()
        super().close()


def pedir(metodo, url, prazo, corpo=None, tipo="application/json"):
    """Devolve (status, corpo decodificado ou None se não é JSON, cabeçalhos)."""
    dados = None if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8")
    cabecalhos = {"Connection": "close"} if corpo is None else {"Connection": "close", "Content-Type": tipo}
    partes = urlsplit(url)
    rota = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
    conexao = _conectar(partes, prazo)
    try:
        conexao.request(metodo, rota, dados, cabecalhos)
        with conexao.getresponse() as resposta:
            return resposta.status, _decodificar(resposta.read()), resposta.headers
    except (OSError, HTTPException) as erro:
        raise SemResposta(type(erro).__name__) from erro
    finally:
        conexao.close()


def _conectar(partes, prazo):
    limite = time.monotonic() + prazo

    def responder(sock, *posicionais, **nomeados):
        resposta = HTTPResponse(sock, *posicionais, **nomeados)
        resposta.fp.close()
        resposta.fp = io.BufferedReader(_LeituraComLimite(sock, limite))
        return resposta

    classe = HTTPSConnection if partes.scheme == "https" else HTTPConnection
    conexao = classe(partes.hostname, partes.port, timeout=prazo)
    conexao.response_class = responder
    return conexao


def _decodificar(bruto):
    try:
        return json.loads(bruto)
    except (ValueError, RecursionError):
        return None
