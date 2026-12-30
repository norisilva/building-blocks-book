"""Caminho principal do contrato, contra o emulador."""
import json
import time
import unittest

from testes.processo import (Processo, apagar_recursos, emulador_responde, evento, precisa_do_boto3,
                             prefixo_novo)


@precisa_do_boto3
class Caminho(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not emulador_responde():
            raise unittest.SkipTest("o emulador não responde em http://localhost:4566")
        cls.prefixo = prefixo_novo()
        cls.addClassCleanup(apagar_recursos, cls.prefixo)
        cls.ponte = Processo(PONTE_PREFIXO=cls.prefixo, AWS_PROFILE="perfil-que-nao-existe",
                             HTTP_PROXY="http://127.0.0.1:1", http_proxy="http://127.0.0.1:1")
        cls.addClassCleanup(cls.ponte.encerrar)

    def setUp(self):
        self.topico = f"/v1/topicos/exemplo.{self._testMethodName.replace('_', '-')[:50]}"
        self.rota = self.topico + "/assinaturas/leitor.um"

    def assinar(self, **parametros):
        return self.ponte.pedir("PUT", self.rota, parametros)

    def publicar(self, id_="a-1", **extras):
        status, corpo = self.ponte.pedir("POST", self.topico + "/mensagens", evento(id_, **extras))
        self.assertEqual(status, 202, corpo)
        return corpo

    def ler(self, rota=None, **parametros):
        status, corpo = self.ponte.pedir("POST", (rota or self.rota) + "/leituras", {"espera_segundos": 15, **parametros})
        self.assertEqual(status, 200, corpo)
        return corpo["mensagens"]

    def rejeitar(self, recibo, **parametros):
        return self.ponte.pedir("POST", self.rota + "/rejeicoes", {"recibos": [recibo], **parametros})

    def test_assinar_e_idempotente_e_arredonda(self):
        self.assertEqual(self.assinar(), (201, {"max_entregas": 5, "visibilidade_segundos": 30}))
        self.assertEqual(self.assinar(max_entregas=2, visibilidade_segundos=1.5),
                         (200, {"max_entregas": 2, "visibilidade_segundos": 2}))

    def test_publicar_ler_confirmar(self):
        self.assertEqual(self.publicar("cedo")["assinaturas"], 0)
        self.assinar()
        self.ponte.pedir("PUT", self.topico + "/assinaturas/leitor.dois", {})
        primeira = self.publicar(data={"texto": "ação 😀 \u0001 \uffff"})
        self.assertEqual(primeira["assinaturas"], 2)
        self.assertGreater(self.publicar("a-2")["posicao"], primeira["posicao"])
        copia = self.ler(self.topico + "/assinaturas/leitor.dois", max=1)
        self.assertEqual(len(copia), 1)
        mensagens = []
        while len(mensagens) < 2 and (lidas := self.ler()):
            mensagens += lidas
        por_id = {mensagem["evento"]["id"]: mensagem for mensagem in mensagens}
        self.assertEqual(set(por_id), {"a-1", "a-2"})
        self.assertEqual(por_id["a-1"]["evento"], evento(data={"texto": "ação 😀 \u0001 \uffff"}))
        self.assertEqual(por_id["a-1"]["entregas"], 1)
        recibo = por_id["a-1"]["recibo"]
        confirmar = {"recibos": [recibo, "inventado"]}
        self.assertEqual(self.ponte.pedir("POST", self.rota + "/confirmacoes", confirmar),
                         (200, {"confirmados": [recibo], "desconhecidos": ["inventado"]}))
        self.assertEqual(self.ponte.pedir("POST", self.rota + "/confirmacoes", {"recibos": [recibo]}),
                         (200, {"confirmados": [], "desconhecidos": [recibo]}))

    def test_recibo_de_outra_assinatura_e_desconhecido(self):
        self.assinar()
        self.publicar()
        recibo = self.ler()[0]["recibo"]
        outra = self.topico + "/assinaturas/outra"
        self.ponte.pedir("PUT", outra, {})
        self.assertEqual(self.ponte.pedir("POST", outra + "/confirmacoes", {"recibos": [recibo]})[1]["desconhecidos"],
                         [recibo])

    def test_prazo_vencido_reentrega_e_invalida_recibo(self):
        self.assinar(visibilidade_segundos=1)
        self.publicar()
        antigo = self.ler()[0]
        nova = self.ler()[0]
        self.assertNotEqual(nova["recibo"], antigo["recibo"])
        self.assertGreaterEqual(nova["entregas"], 2)
        self.assertEqual(self.rejeitar(antigo["recibo"])[1]["desconhecidos"], [antigo["recibo"]])

    def test_rejeitar_com_atraso_respeita_o_atraso(self):
        self.assinar()
        self.publicar()
        recibo = self.ler()[0]["recibo"]
        inicio = time.monotonic()
        self.assertEqual(self.rejeitar(recibo, atraso_segundos=1.2), (200, {"rejeitados": [recibo], "desconhecidos": []}))
        self.assertEqual(self.ler()[0]["entregas"], 2)
        self.assertGreaterEqual(time.monotonic() - inicio, 1.2)

    def test_rejeicao_definitiva_mortas_reenvio_e_saude(self):
        self.assinar()
        posicao = self.publicar(data={"texto": "ação"})["posicao"]
        self.rejeitar(self.ler()[0]["recibo"], definitivo=True, motivo="dado inválido")
        for _ in range(2):  # listar não gasta nem esconde a morta
            status, corpo = self.ponte.pedir("GET", self.rota + "/mortas?max=5")
            self.assertEqual((status, len(corpo["mortas"])), (200, 1))
        morta = corpo["mortas"][0]
        self.assertRegex(morta.pop("morta_em"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(morta, {"posicao": posicao, "entregas": 1, "motivo": "dado inválido",
                                 "evento": evento(data={"texto": "ação"})})
        status, saude = self.ponte.pedir("GET", "/saude")
        self.assertEqual((status, saude["estado"], saude["pronto"]), (200, "ok", True))
        contagem = [a for a in saude["assinaturas"] if self.topico.endswith("/" + a["topico"])]
        self.assertEqual([(a["assinatura"], a["mortas"]) for a in contagem], [("leitor.um", 1)])
        self.assertEqual(self.ponte.pedir("POST", f"{self.rota}/mortas/1/reenvio")[0], 404)
        self.assertEqual(self.ponte.pedir("POST", f"{self.rota}/mortas/{posicao}/reenvio")[0], 204)
        self.assertEqual(self.ler()[0]["entregas"], 1)
        self.assertEqual(self.ponte.pedir("GET", self.rota + "/mortas")[1], {"mortas": []})

    def test_limite_de_entregas_leva_as_mortas(self):
        self.assinar(max_entregas=1)
        self.publicar()
        self.rejeitar(self.ler()[0]["recibo"])
        self.assertEqual(self.ler(espera_segundos=2), [])
        mortas = self.ponte.pedir("GET", self.rota + "/mortas")[1]["mortas"]
        self.assertEqual([(m["entregas"], m["motivo"]) for m in mortas], [(1, "limite de entregas")])

    def test_evento_no_limite_cabe_ate_nas_mortas(self):
        self.assinar()
        vazio = len(self.corpo_com(""))
        corpo = self.corpo_com("x" * (255 * 1024 - vazio))
        self.assertEqual(self.ponte.pedir("POST", self.topico + "/mensagens", corpo)[0], 202)
        recibo = self.ler()[0]["recibo"]
        self.assertEqual(self.rejeitar(recibo, definitivo=True, motivo="😀" * 200)[1]["rejeitados"], [recibo])

    @staticmethod
    def corpo_com(texto):
        return json.dumps(evento(data=texto)).encode("utf-8")

    def test_reinicio_mantem_mensagem_e_perde_recibo(self):
        self.assinar(visibilidade_segundos=3)
        self.publicar()
        recibo = self.ler()[0]["recibo"]
        outra = Processo(PONTE_PREFIXO=self.prefixo)
        self.addCleanup(outra.encerrar)
        status, corpo = outra.pedir("POST", self.rota + "/confirmacoes", {"recibos": [recibo]})
        self.assertEqual((status, corpo["desconhecidos"]), (200, [recibo]))
        status, corpo = outra.pedir("POST", self.rota + "/leituras", {"espera_segundos": 15})
        self.assertEqual([m["entregas"] for m in corpo["mensagens"]], [2])

    def test_assinatura_inexistente_responde_404(self):
        for metodo, rota in (("POST", "/leituras"), ("GET", "/mortas")):
            self.assertEqual(self.ponte.pedir(metodo, self.rota + rota)[0], 404)
