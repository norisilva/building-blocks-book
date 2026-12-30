"""Cliente do contrato do transporte (docs/CONTRATO-DO-TRANSPORTE.md)."""
from ingestao.http_json import SemResposta, pedir

PRAZO_SEGUNDOS = 5
LIMITE_DO_MOTIVO = 200


class ErroDeTransporte(Exception):
    """O transporte não respondeu ou recusou a operação."""


class AssinaturaInexistente(ErroDeTransporte):
    """O transporte está de pé, mas perdeu a assinatura."""


class Transporte:
    def __init__(self, url, assinatura):
        self._topicos = f"{url}/v1/topicos"
        self._assinatura = assinatura

    def assinar(self, topico, max_entregas, visibilidade_segundos):
        parametros = {"max_entregas": max_entregas, "visibilidade_segundos": visibilidade_segundos}
        self._pedir("PUT", self._rota(topico), parametros, (200, 201))

    def ler(self, topico, maximo):
        corpo = self._pedir("POST", self._rota(topico, "/leituras"), {"max": maximo, "espera_segundos": 0})
        if not isinstance(corpo, dict) or not isinstance(corpo.get("mensagens"), list):
            raise ErroDeTransporte("leitura com corpo inesperado")
        return corpo["mensagens"]

    def confirmar(self, topico, recibo):
        """Diz se o recibo ainda valia."""
        corpo = self._pedir("POST", self._rota(topico, "/confirmacoes"), {"recibos": [recibo]})
        return recibo not in ((corpo or {}).get("desconhecidos") or [])

    def rejeitar(self, topico, recibos, motivo, atraso=0, definitivo=False):
        self._pedir("POST", self._rota(topico, "/rejeicoes"), {
            "recibos": recibos, "atraso_segundos": atraso, "definitivo": definitivo,
            "motivo": motivo[:LIMITE_DO_MOTIVO]})

    def publicar(self, topico, evento):
        """Devolve a contagem de assinaturas, ou None se o transporte não a informa."""
        corpo = self._pedir("POST", f"{self._topicos}/{topico}/mensagens", evento, (202,),
                            "application/cloudevents+json")
        return (corpo or {}).get("assinaturas")

    def _rota(self, topico, acao=""):
        return f"{self._topicos}/{topico}/assinaturas/{self._assinatura}{acao}"

    @staticmethod
    def _pedir(metodo, url, corpo, aceitos=(200,), tipo="application/json"):
        try:
            status, resposta, _ = pedir(metodo, url, PRAZO_SEGUNDOS, corpo, tipo)
        except SemResposta as erro:
            raise ErroDeTransporte(f"sem resposta: {erro}") from erro
        if status == 404:
            raise AssinaturaInexistente("status 404")
        if status not in aceitos:
            raise ErroDeTransporte(f"status {status}")
        return resposta
