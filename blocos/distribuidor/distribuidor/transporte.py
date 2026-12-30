"""Cliente do contrato em docs/CONTRATO-DO-TRANSPORTE.md."""

import http.client
import json
import urllib.error
import urllib.request

PRAZO_SEGUNDOS = 10


class FalhaDoTransporte(Exception):
    """Falha que pode passar. `status` é nulo quando não houve resposta."""

    def __init__(self, motivo, status=None):
        super().__init__(motivo)
        self.status = status


def _codificar(corpo):
    """JSON sem escape de acento, que faria um evento dentro do limite passar dele."""
    texto = json.dumps(corpo, ensure_ascii=False, separators=(",", ":"))
    # Meio par substituto não existe em UTF-8: só ele sai como escape.
    return texto.encode("utf-8", "backslashreplace")


class Transporte:
    def __init__(self, url, topico, assinatura):
        self._url = url
        self._assinatura = f"/v1/topicos/{topico}/assinaturas/{assinatura}"
        # Sem procurador (proxy): o transporte é vizinho, e não um endereço externo.
        self._abrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def assinar(self, max_entregas, visibilidade_segundos):
        self._pedir("PUT", self._assinatura, {
            "max_entregas": max_entregas, "visibilidade_segundos": visibilidade_segundos})

    def ler(self, maximo, espera_segundos):
        resposta = self._pedir("POST", f"{self._assinatura}/leituras",
                               {"max": maximo, "espera_segundos": espera_segundos},
                               PRAZO_SEGUNDOS + espera_segundos)
        try:
            return [(mensagem["recibo"], mensagem["evento"]) for mensagem in resposta["mensagens"]]
        except (KeyError, TypeError):
            raise FalhaDoTransporte("leitura com resposta fora do contrato") from None

    def publicar(self, topico, evento):
        """Devolve quantas assinaturas receberam a cópia, ou None se não se sabe."""
        return self._pedir("POST", f"/v1/topicos/{topico}/mensagens", evento,
                           tipo="application/cloudevents+json").get("assinaturas")

    def confirmar(self, recibo):
        return self._encerrar("confirmacoes", "confirmados", {"recibos": [recibo]})

    def rejeitar(self, recibos, atraso_segundos):
        return self._encerrar("rejeicoes", "rejeitados", {
            "recibos": recibos, "atraso_segundos": atraso_segundos, "definitivo": False})

    def rejeitar_em_definitivo(self, recibo, motivo):
        return self._encerrar("rejeicoes", "rejeitados", {
            "recibos": [recibo], "definitivo": True, "motivo": motivo[:200]})

    def _encerrar(self, operacao, campo, corpo):
        """Devolve quantos recibos o transporte reconheceu."""
        resposta = self._pedir("POST", f"{self._assinatura}/{operacao}", corpo)
        return len(resposta.get(campo) or [])

    def _pedir(self, metodo, caminho, corpo, prazo=PRAZO_SEGUNDOS, tipo="application/json"):
        pedido = urllib.request.Request(self._url + caminho, _codificar(corpo),
                                        {"Content-Type": tipo}, method=metodo)
        try:
            with self._abrir(pedido, timeout=prazo) as resposta:
                conteudo = json.load(resposta)
        except urllib.error.HTTPError as erro:
            erro.close()
            raise FalhaDoTransporte(f"transporte respondeu {erro.code}", erro.code) from None
        except (OSError, http.client.HTTPException, ValueError) as erro:
            raise FalhaDoTransporte(f"transporte sem resposta ({type(erro).__name__})") from None
        if not isinstance(conteudo, dict):
            raise FalhaDoTransporte("resposta fora do contrato")
        return conteudo
