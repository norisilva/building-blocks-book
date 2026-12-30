"""Cliente do contrato descrito em docs/CONTRATO-DO-TRANSPORTE.md."""

import http.client
import json
import urllib.error
import urllib.request

PRAZO_SEGUNDOS = 10
MOTIVO_MAXIMO = 200


class ErroTransporte(Exception):
    """Falha ao falar com o transporte. `status` é nulo quando não houve resposta."""

    def __init__(self, operacao, status=None):
        super().__init__(f"{operacao}: {f'status {status}' if status else 'sem resposta valida'}")
        self.status = status


def _mensagem_valida(mensagem):
    return (isinstance(mensagem, dict) and isinstance(mensagem.get("recibo"), str)
            and isinstance(mensagem.get("evento"), dict))


class Transporte:
    def __init__(self, config):
        self._parametros = config["transporte"]
        self._leitura = config["leitura"]
        base = self._parametros["url"].rstrip("/") + "/v1/topicos/"
        self._saida = f"{base}{config['saida']['topico']}/mensagens"
        self._assinatura = f"{base}{config['origem']['topico']}/assinaturas/{config['assinatura']}"
        # Sem proxy: variável de ambiente da máquina não deve desviar o tráfego do bloco.
        self._cliente = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def assinar(self):
        parametros = {nome: self._parametros[nome] for nome in ("max_entregas", "visibilidade_segundos")}
        self._pedir("assinar", "PUT", self._assinatura, parametros)

    def ler(self, uma_por_vez=False):
        prazo = PRAZO_SEGUNDOS + self._leitura["espera_segundos"]
        corpo = {**self._leitura, "max": 1} if uma_por_vez else self._leitura
        mensagens = self._pedir("ler", "POST", self._assinatura + "/leituras", corpo, prazo=prazo).get("mensagens")
        if not isinstance(mensagens, list) or not all(map(_mensagem_valida, mensagens)):
            raise ErroTransporte("ler")
        return mensagens

    def publicar(self, evento):
        """Devolve quantas assinaturas receberam a cópia, ou None se o transporte não informa."""
        resposta = self._pedir("publicar", "POST", self._saida, evento, "application/cloudevents+json")
        return resposta.get("assinaturas")

    def confirmar(self, recibo):
        """Devolve falso se o prazo de visibilidade do recibo já venceu."""
        resposta = self._pedir("confirmar", "POST", self._assinatura + "/confirmacoes", {"recibos": [recibo]})
        return recibo not in resposta.get("desconhecidos", [])

    def rejeitar(self, recibos, motivo, atraso=0, definitivo=False):
        """Devolve quantos recibos o transporte ainda reconhecia."""
        resposta = self._pedir("rejeitar", "POST", self._assinatura + "/rejeicoes", {
            "recibos": recibos, "atraso_segundos": atraso, "definitivo": definitivo,
            "motivo": motivo[:MOTIVO_MAXIMO]})
        return len(recibos) - len(resposta.get("desconhecidos", []))

    def _pedir(self, operacao, metodo, url, corpo, tipo="application/json", prazo=PRAZO_SEGUNDOS):
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        pedido = urllib.request.Request(url, dados, {"Content-Type": tipo}, method=metodo)
        try:
            with self._cliente.open(pedido, timeout=prazo) as resposta:
                conteudo = json.load(resposta)
        except urllib.error.HTTPError as erro:
            erro.close()
            raise ErroTransporte(operacao, erro.code) from None
        except (OSError, http.client.HTTPException, ValueError):
            raise ErroTransporte(operacao) from None
        if not isinstance(conteudo, dict):
            raise ErroTransporte(operacao)
        return conteudo
