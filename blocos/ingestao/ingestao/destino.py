"""Cliente do produto (contrato/destino.openapi.json)."""
import json

from ingestao.http_json import SemResposta, pedir


class DestinoIndisponivel(Exception):
    """Falha temporária: outra tentativa pode dar certo."""


class EventoRecusado(Exception):
    """O produto respondeu 422: o evento nunca será aceito."""


class Destino:
    def __init__(self, url, prazo):
        self._url = url
        self._prazo = prazo

    def entregar(self, evento):
        """Devolve o objeto a publicar, ou None se não há nada a publicar."""
        try:
            status, corpo, _ = pedir("POST", self._url, self._prazo, evento, "application/cloudevents+json")
        except SemResposta as erro:
            raise DestinoIndisponivel(f"sem resposta: {erro}") from erro
        if status == 204:
            return None
        if status == 422:
            raise EventoRecusado
        if status != 200:
            raise DestinoIndisponivel(f"status {status}")
        if not isinstance(corpo, dict) or not _publicavel(corpo):
            raise DestinoIndisponivel("corpo que não é objeto JSON válido")
        return corpo


def _publicavel(corpo):
    """NaN, infinito e substituto UTF-16 solto passam na leitura, mas não formam JSON em UTF-8."""
    try:
        json.dumps(corpo, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        return False
    return True


def saudavel(url, prazo):
    """Sonda da pausa: GET com status 200."""
    try:
        return pedir("GET", url, prazo)[0] == 200
    except SemResposta:
        return False
