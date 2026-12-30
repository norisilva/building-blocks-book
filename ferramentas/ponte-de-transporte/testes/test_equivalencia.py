"""A mesma sequência de chamadas contra o transporte-local e contra a ponte, com respostas iguais.

Só o que o contrato deixa livre é trocado por um rótulo: recibo, posição e instante da morte.
As diferenças de propósito estão no README e ficam fora da sequência.
"""
import json
import tempfile
import unittest

from testes.processo import (PASTA, Processo, apagar_recursos, emulador_responde, evento, precisa_do_boto3,
                             prefixo_novo)

TOPICO = "/v1/topicos/exemplo.pedidos"
LEITOR = TOPICO + "/assinaturas/leitor.um"
LEITURA = {"espera_segundos": 15}
COMPLETO = evento("a-1", subject="s", time="2030-01-15T12:00:00Z", entregas=2, extensao=True,
                  data={"texto": "ação 😀 \u0001 \uffff", "lista": [1, 2.5, None, {}]})


def sequencia(pedir):
    """Faz as chamadas; `pedir` devolve o corpo, para a chamada seguinte usar recibo e posição."""
    def recibo_da_leitura():
        return pedir("POST", LEITOR + "/leituras", LEITURA)["mensagens"][0]["recibo"]

    pedir("POST", TOPICO + "/mensagens", evento("cedo"))
    pedir("PUT", LEITOR, {})
    pedir("PUT", LEITOR, {"max_entregas": 2, "visibilidade_segundos": 60})
    pedir("POST", LEITOR + "/leituras", {})
    pedir("GET", LEITOR + "/mortas")
    posicao = pedir("POST", TOPICO + "/mensagens", COMPLETO)["posicao"]
    primeiro = recibo_da_leitura()
    pedir("GET", "/v1/topicos")
    pedir("POST", LEITOR + "/rejeicoes", {"recibos": [primeiro, primeiro, "inventado"], "motivo": "descartado"})
    pedir("POST", LEITOR + "/confirmacoes", {"recibos": [primeiro]})
    pedir("POST", LEITOR + "/rejeicoes", {"recibos": [recibo_da_leitura()]})
    pedir("POST", LEITOR + "/leituras", {"espera_segundos": 2})  # esgotou as duas entregas
    pedir("GET", LEITOR + "/mortas?max=1")
    pedir("GET", "/saude")
    pedir("POST", f"{LEITOR}/mortas/{posicao}/reenvio")
    pedir("POST", f"{LEITOR}/mortas/{posicao}/reenvio")
    pedir("POST", LEITOR + "/rejeicoes", {"recibos": [recibo_da_leitura()], "definitivo": True, "motivo": "inválido"})
    pedir("GET", LEITOR + "/mortas")
    pedir("POST", TOPICO + "/mensagens", evento("a-2"))
    ultimo = recibo_da_leitura()
    pedir("POST", LEITOR + "/confirmacoes", {"recibos": [ultimo, "inventado"]})
    pedir("POST", LEITOR + "/confirmacoes", {"recibos": [ultimo]})
    pedir("GET", "/v1/topicos")
    recusas(pedir)


def recusas(pedir):
    for corpo in (b"{", b"", b"\xff", b"[]", b"[" * 101 + b"]" * 101, {"id": "x"}, evento(specversion="0.3"),
                  evento(time="ontem"), evento(subject=1), evento(entregas="1"), b" " * (256 * 1024 + 1)):
        pedir("POST", TOPICO + "/mensagens", corpo)
    for corpo in ({"max_entregas": 0}, {"max_entregas": 1.5}, {"visibilidade_segundos": 0.05}, [], b"{"):
        pedir("PUT", LEITOR, corpo)
    for corpo in ({"max": 101}, {"max": True}, {"espera_segundos": 21}):
        pedir("POST", LEITOR + "/leituras", corpo)
    for corpo in ({}, {"recibos": []}, {"recibos": [1]}, {"recibos": ["x"] * 101}):
        pedir("POST", LEITOR + "/confirmacoes", corpo)
    for extras in ({"atraso_segundos": 3601}, {"definitivo": 1}, {"motivo": "x" * 201}):
        pedir("POST", LEITOR + "/rejeicoes", {"recibos": ["x"], **extras})
    for maximo in ("0", "501", "x", ""):
        pedir("GET", f"{LEITOR}/mortas?max={maximo}")
    ausente = TOPICO + "/assinaturas/ausente"
    pedir("POST", ausente + "/leituras", {})
    pedir("POST", ausente + "/confirmacoes", {"recibos": ["x"]})
    pedir("POST", ausente + "/rejeicoes", {"recibos": ["x"]})
    pedir("GET", ausente + "/mortas")
    pedir("POST", ausente + "/mortas/1/reenvio")
    pedir("PUT", "/v1/topicos/Maiuscula/assinaturas/a", {})
    pedir("PUT", "/v1/topicos/com%2Fbarra/assinaturas/a", {})
    pedir("GET", "/outra")
    pedir("DELETE", LEITOR)


class Gravador:
    """Guarda cada resposta com os valores livres trocados por rótulos, na ordem em que aparecem."""
    def __init__(self, processo):
        self._processo, self._rotulos, self.respostas = processo, {}, []

    def __call__(self, metodo, caminho, corpo=None):
        status, resposta = self._processo.pedir(metodo, caminho, corpo)
        self.respostas.append((status, self._rotular(resposta)))
        return resposta

    def _rotular(self, valor, campo=None):
        if isinstance(valor, dict):
            return {nome: self._rotular(item, nome) for nome, item in valor.items() if nome not in ("bloco", "versao")}
        if isinstance(valor, list):
            return [self._rotular(item, campo) for item in valor]
        if campo == "morta_em":
            return "instante"
        if campo in ("recibo", "posicao") or isinstance(valor, str) and valor in self._rotulos:
            return self._rotulos.setdefault(valor, f"{campo}-{len(self._rotulos)}")
        return valor


@precisa_do_boto3
class Equivalencia(unittest.TestCase):
    maxDiff = None

    def gravar(self, processo):
        self.addCleanup(processo.encerrar)
        gravador = Gravador(processo)
        sequencia(gravador)
        return gravador.respostas

    def test_mesma_sequencia_mesmas_respostas(self):
        if not emulador_responde():
            self.skipTest("o emulador não responde em http://localhost:4566")
        dados = tempfile.TemporaryDirectory()
        self.addCleanup(dados.cleanup)
        prefixo = prefixo_novo()
        self.addCleanup(apagar_recursos, prefixo)
        local = self.gravar(Processo(PASTA.parent / "transporte-local", "transporte_local",
                                     TRANSPORTE_PORTA="0", TRANSPORTE_HOST="127.0.0.1", TRANSPORTE_DADOS=dados.name))
        ponte = self.gravar(Processo(PONTE_PREFIXO=prefixo))
        self.assertEqual(len(local), len(ponte))
        for numero, (esperada, obtida) in enumerate(zip(local, ponte), 1):
            with self.subTest(chamada=numero):
                self.assertEqual(json.dumps(obtida, sort_keys=True), json.dumps(esperada, sort_keys=True))
