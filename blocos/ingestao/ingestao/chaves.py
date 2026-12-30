"""Cliente do bloco idempotencia."""
from enum import Enum, auto
from typing import NamedTuple
from urllib.parse import quote

from ingestao.http_json import SemResposta, pedir


class Situacao(Enum):
    NOVA = auto()
    CONCLUIDA = auto()
    EM_ANDAMENTO = auto()


class Reserva(NamedTuple):
    situacao: Situacao
    dono: str = None
    esperar_segundos: int = 0


class ErroDeChaves(Exception):
    """A operação sobre a chave não foi feita."""


class ChavesIndisponiveis(ErroDeChaves):
    """Falha de conexão, fim do prazo ou status 5xx."""


class PedidoRecusado(ErroDeChaves):
    """A idempotencia está de pé e não aceitou o pedido: erro de configuração ou de contrato."""


class Chaves:
    def __init__(self, url, reserva_segundos, validade_segundos, prazo):
        self._url = f"{url}/v1/chaves/"
        self._prazos = {"reserva_segundos": reserva_segundos, "validade_segundos": validade_segundos}
        self._prazo = prazo

    def reservar(self, chave):
        status, corpo, cabecalhos = self._pedir("PUT", chave, corpo=self._prazos)
        if status == 201 and isinstance(corpo, dict) and isinstance(corpo.get("dono"), str):
            return Reserva(Situacao.NOVA, dono=corpo["dono"])
        if status == 200:
            return Reserva(Situacao.CONCLUIDA)
        if status == 409:
            return Reserva(Situacao.EM_ANDAMENTO, esperar_segundos=_segundos(cabecalhos.get("Retry-After")))
        raise _erro_do_status(status)

    def concluir(self, chave, dono):
        self._exigir_204(self._pedir("POST", chave, "/conclusao", {"dono": dono}))

    def liberar(self, chave, dono):
        self._exigir_204(self._pedir("DELETE", chave, f"?dono={quote(dono, safe='')}"))

    def _pedir(self, metodo, chave, sufixo="", corpo=None):
        try:
            return pedir(metodo, self._url + chave + sufixo, self._prazo, corpo)
        except SemResposta as erro:
            raise ChavesIndisponiveis(f"sem resposta: {erro}") from erro

    @staticmethod
    def _exigir_204(resposta):
        if resposta[0] != 204:
            raise _erro_do_status(resposta[0])


def _erro_do_status(status):
    return (ChavesIndisponiveis if status >= 500 else PedidoRecusado)(f"status {status}")


def _segundos(retry_after):
    try:
        return min(max(int(retry_after), 1), 3600)
    except (TypeError, ValueError):
        return 1
