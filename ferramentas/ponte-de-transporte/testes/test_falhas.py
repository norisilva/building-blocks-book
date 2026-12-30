"""Falhas do provedor, recursos apagados por fora e leitores que dividem a assinatura."""
import json
import socket
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from testes.desvio import Desvio
from testes.processo import (Processo, apagar_recursos, emulador_responde, evento, precisa_do_boto3,
                             prefixo_novo)


@precisa_do_boto3
class Falhas(unittest.TestCase):
    def setUp(self):
        if not emulador_responde():
            self.skipTest("o emulador não responde em http://localhost:4566")
        self.prefixo = prefixo_novo()
        self.addCleanup(apagar_recursos, self.prefixo)
        self.desvio = Desvio()
        self.addCleanup(self.desvio.encerrar)
        self.ponte = self.subir()
        self.topico = "/v1/topicos/exemplo.falhas"
        self.rota = self.topico + "/assinaturas/leitor.um"
        self.ponte.pedir("PUT", self.rota, {})

    def subir(self):
        ponte = Processo(PONTE_PREFIXO=self.prefixo, PONTE_ENDPOINT=self.desvio.endereco)
        self.addCleanup(ponte.encerrar)
        return ponte

    def publicar(self, id_="a-1"):
        return self.ponte.pedir("POST", self.topico + "/mensagens", evento(id_))

    def ler(self, ponte=None, **parametros):
        status, corpo = (ponte or self.ponte).pedir("POST", self.rota + "/leituras",
                                                    {"espera_segundos": 15, **parametros})
        self.assertEqual(status, 200, corpo)
        return corpo["mensagens"]

    def confirmar(self, recibo):
        return self.ponte.pedir("POST", self.rota + "/confirmacoes", {"recibos": [recibo]})

    def test_queda_do_emulador_e_volta_sem_reiniciar_a_ponte(self):
        self.publicar()
        self.assertEqual(self.ponte.pedir("GET", "/saude")[0], 200)
        self.desvio.fora = True
        for metodo, rota, corpo in (("PUT", self.rota, {}), ("POST", self.topico + "/mensagens", evento()),
                                    ("POST", self.rota + "/leituras", {}), ("GET", self.rota + "/mortas", None),
                                    ("GET", "/v1/topicos", None)):
            with self.subTest(rota):
                status, problema = self.ponte.pedir(metodo, rota, corpo)
                self.assertEqual((status, problema["type"].rsplit(":", 1)[1]), (500, "falha-interna"))
        status, saude = self.ponte.pedir("GET", "/saude")
        self.assertEqual((status, saude["estado"], saude["pronto"]), (503, "indisponivel", True))
        self.desvio.fora = False
        self.assertEqual([(m["evento"]["id"], m["entregas"]) for m in self.ler()], [("a-1", 1)])
        self.assertEqual(self.ponte.pedir("GET", "/saude")[1]["estado"], "ok")

    def test_erro_do_provedor_ao_publicar_vira_500_e_log_sem_o_evento(self):
        self.desvio.com_erro = {"Publish"}
        self.assertEqual(self.publicar("id-do-evento")[0], 500)
        linha = next(json.loads(linha) for linha in self.ponte.linhas if "falha ao atender" in linha)
        self.assertEqual((linha["nivel"], linha["erro"]), ("erro", "Indisponivel"))
        self.assertNotIn("id-do-evento", "".join(self.ponte.linhas))
        self.desvio.com_erro = set()
        self.assertEqual(self.publicar()[0], 202)

    def test_confirmacao_que_falhou_aceita_o_mesmo_recibo(self):
        self.publicar()
        recibo = self.ler()[0]["recibo"]
        self.desvio.com_erro = {"DeleteMessage"}
        self.assertEqual(self.confirmar(recibo)[0], 500)
        self.desvio.com_erro = set()
        self.assertEqual(self.confirmar(recibo), (200, {"confirmados": [recibo], "desconhecidos": []}))

    def test_rejeicao_definitiva_repetida_deixa_uma_morta_so(self):
        posicao = self.publicar()[1]["posicao"]
        rejeicao = {"recibos": [self.ler()[0]["recibo"]], "definitivo": True}
        self.desvio.com_erro = {"DeleteMessage"}  # a cópia entra nas mortas e a original não sai
        self.assertEqual(self.ponte.pedir("POST", self.rota + "/rejeicoes", rejeicao)[0], 500)
        self.desvio.com_erro = set()
        self.assertEqual(self.ponte.pedir("POST", self.rota + "/rejeicoes", rejeicao)[0], 200)
        mortas = self.ponte.pedir("GET", self.rota + "/mortas")[1]["mortas"]
        self.assertEqual([morta["posicao"] for morta in mortas], [posicao])
        reenvio = f"{self.rota}/mortas/{posicao}/reenvio"
        self.assertEqual([self.ponte.pedir("POST", reenvio)[0] for _ in range(2)], [204, 404])

    def test_recibo_vale_o_prazo_inteiro_quando_a_mensagem_chega_durante_a_espera(self):
        self.desvio.segurar_leitura = 2.5  # o provedor só responde depois de quase toda a visibilidade
        self.ponte.pedir("PUT", self.rota, {"visibilidade_segundos": 3})
        self.publicar()
        recibo = self.ler()[0]["recibo"]
        time.sleep(1)
        self.assertEqual(self.confirmar(recibo), (200, {"confirmados": [recibo], "desconhecidos": []}))

    def test_falha_ao_enterrar_a_esgotada_nao_perde_a_boa(self):
        self.ponte.pedir("PUT", self.rota, {"max_entregas": 1, "visibilidade_segundos": 3})
        ruim = self.publicar("ruim")[1]["posicao"]
        self.ponte.pedir("POST", self.rota + "/rejeicoes", {"recibos": [self.ler()[0]["recibo"]]})
        self.publicar("boa")
        self.desvio.com_erro = {"SendMessage"}
        boas = self.ler()
        self.assertEqual([(m["evento"]["id"], m["entregas"]) for m in boas], [("boa", 1)])
        self.assertEqual(self.confirmar(boas[0]["recibo"])[1]["confirmados"], [boas[0]["recibo"]])
        self.assertIn("esgotada", "".join(self.ponte.linhas))
        self.desvio.com_erro = set()
        self.assertEqual(self.ler(espera_segundos=5), [])
        mortas = self.ponte.pedir("GET", self.rota + "/mortas")[1]["mortas"]
        self.assertEqual([(m["posicao"], m["motivo"]) for m in mortas], [(ruim, "limite de entregas")])

    def test_assinatura_pela_metade_nao_conta_como_criada(self):
        rota = self.topico + "/assinaturas/pela.metade"
        self.desvio.com_erro = {"Subscribe"}
        self.assertEqual(self.ponte.pedir("PUT", rota, {})[0], 500)
        self.desvio.com_erro = set()
        self.assertEqual(self.ponte.pedir("POST", rota + "/leituras", {})[0], 404)
        self.assertEqual([a["assinatura"] for a in self.ponte.pedir("GET", "/saude")[1]["assinaturas"]], ["leitor.um"])
        self.assertEqual([self.ponte.pedir("PUT", rota, {})[0] for _ in range(2)], [201, 200])

    def test_reenvio_feito_responde_204_mesmo_se_a_devolucao_das_outras_falha(self):
        posicoes = [self.publicar(id_)[1]["posicao"] for id_ in ("a-1", "a-2")]
        recibos = []
        while len(recibos) < 2:
            recibos += [mensagem["recibo"] for mensagem in self.ler()]
        self.ponte.pedir("POST", self.rota + "/rejeicoes", {"recibos": recibos, "definitivo": True})
        self.desvio.com_erro = {"ChangeMessageVisibility"}
        self.assertEqual(self.ponte.pedir("POST", f"{self.rota}/mortas/{posicoes[0]}/reenvio")[0], 204)

    def test_leitor_que_cai_devolve_a_mensagem_antes_do_prazo(self):
        rota = self.rota + "/leituras"
        corpo = b'{"espera_segundos": 15}'
        with socket.create_connection(("127.0.0.1", self.ponte.porta), timeout=30) as conexao:
            conexao.sendall(f"POST {rota} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(corpo)}\r\n\r\n".encode() + corpo)
            time.sleep(0.3)  # a ponte já está esperando no provedor quando o leitor cai
        self.publicar()
        self.assertEqual(len(self.ler()), 1)  # o prazo de visibilidade, de 30 s, é maior que a espera

    def test_recursos_apagados_por_fora_pedem_nova_assinatura(self):
        self.publicar()
        recibo = self.ler()[0]["recibo"]
        apagar_recursos(self.prefixo)
        self.assertEqual(self.confirmar(recibo)[0], 404)
        self.assertEqual(self.ponte.pedir("POST", self.rota + "/leituras", {})[0], 404)
        self.assertEqual(self.publicar()[1]["assinaturas"], 0)
        self.assertEqual(self.ponte.pedir("PUT", self.rota, {})[0], 201)
        self.assertEqual(self.publicar("a-2")[1]["assinaturas"], 1)
        self.assertEqual(self.ler()[0]["evento"]["id"], "a-2")

    def test_leitores_e_pontes_dividem_as_mensagens_sem_repetir(self):
        outra = self.subir()
        ids = {f"a-{numero}" for numero in range(12)}
        for id_ in ids:
            self.publicar(id_)

        def esvaziar(ponte):
            lidas = []
            while lote := self.ler(ponte, max=5, espera_segundos=2):
                lidas += [mensagem["evento"]["id"] for mensagem in lote]
            return lidas
        with ThreadPoolExecutor(4) as executor:
            lidas = [id_ for parte in executor.map(esvaziar, [self.ponte, outra] * 2) for id_ in parte]
        self.assertEqual(sorted(lidas), sorted(ids))

    def test_leitura_acima_do_lote_do_provedor_e_contagem_por_topico(self):
        for numero in range(12):
            self.publicar(f"a-{numero}")
        self.assertEqual(len(self.ler(max=100)), 12)
        self.assertEqual(self.ponte.pedir("GET", "/v1/topicos"), (200, {"topicos": [
            {"topico": "exemplo.falhas", "mensagens": 12, "assinaturas": [
                {"assinatura": "leitor.um", "pendentes": 0, "em_processamento": 12, "mortas": 0}]}]}))
