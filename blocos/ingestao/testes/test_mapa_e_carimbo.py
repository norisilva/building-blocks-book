import re
import unittest
from datetime import datetime, timezone

from ingestao import carimbo
from ingestao.mapa import ErroDeMapa, aplicar
from testes.exemplos import configuracao, evento_a

AGORA = datetime(2030, 1, 15, 12, tzinfo=timezone.utc)
RASTRO = "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01"


class Mapa(unittest.TestCase):
    def test_01_caminho_obrigatorio(self):
        origem = {"data": {"a": {"b": "segredo"}}}
        self.assertEqual(aplicar({"x": "$.a.b"}, origem), {"x": "segredo"})
        with self.assertRaises(ErroDeMapa) as erro:
            aplicar({"x": "$.a.b.c"}, origem)
        self.assertIn("$.a.b.c", str(erro.exception))
        self.assertNotIn("segredo", str(erro.exception))

    def test_02_padrao(self):
        mapa = {"x": {"$caminho": "$.a", "$padrao": None}, "y": {"$caminho": "$.a", "$padrao": 3}}
        self.assertEqual(aplicar(mapa, {"data": {}}), {"x": None, "y": 3})

    def test_03_constante_com_cara_de_caminho(self):
        self.assertEqual(aplicar({"x": {"$constante": "$.a.b"}}, {"data": {}}), {"x": "$.a.b"})

    def test_04_aninhado(self):
        mapa = {"c": {"e": "$.e", "f": {"$constante": 1}}}
        self.assertEqual(aplicar(mapa, {"data": {"e": "z"}}), {"c": {"e": "z", "f": 1}})

    def test_05_envelope(self):
        self.assertEqual(aplicar({"x": "@.id"}, {"id": "i", "data": {}}), {"x": "i"})

    def test_06_nulo_presente(self):
        mapa = {"x": "$.a", "y": {"$caminho": "$.a", "$padrao": 1}}
        self.assertEqual(aplicar(mapa, {"data": {"a": None}}), {"x": None, "y": None})

    def test_07_data_que_nao_e_objeto(self):
        for data in ("texto", ["a"], None):
            with self.subTest(data=data), self.assertRaises(ErroDeMapa):
                aplicar({"x": "$.a"}, {"data": data})


class Carimbo(unittest.TestCase):
    def canonico(self, evento, entregas=1):
        return carimbo.canonico(evento, entregas, configuracao()["entradas"][0], "produto-exemplo", AGORA, AGORA)

    def test_08_atributos_do_canonico(self):
        evento = self.canonico(evento_a(), entregas=2)
        self.assertRegex(evento.pop("traceparent"), r"^00-[0-9a-f]{32}-[0-9a-f]{16}-01$")
        self.assertEqual(evento, {
            "specversion": "1.0",
            "id": "f6b841f3-54cd-58ff-81f4-d914a5af57f5",
            "source": "urn:bloco:ingestao:produto-exemplo",
            "type": "exemplo.analise.solicitada.v1",
            "time": "2030-01-15T12:00:00Z",
            "subject": "pedido-0001",
            "datacontenttype": "application/json",
            "correlacao": "e88328ac-f55f-5a3e-a649-69c9c54f9c3c",
            "origemtopico": "pedidos.canal-a",
            "origemid": "a-778",
            "recebidoem": "2030-01-15T12:00:00Z",
            "entregas": 2,
            "data": {"identificador": "pedido-0001", "valor_centavos": 12500, "canal_origem": "canal-a"},
        })

    def test_09_valores_de_conferencia(self):
        canonico = self.canonico(evento_a())
        self.assertEqual(canonico["id"], "f6b841f3-54cd-58ff-81f4-d914a5af57f5")
        saida = carimbo.saida(canonico, {}, "x", "produto-exemplo", AGORA)
        self.assertEqual(saida["id"], "dde4ab37-1000-5804-8f09-54bc21b380cb")

    def test_10_reentrega_mantem_identidade(self):
        um, dois = self.canonico(evento_a()), self.canonico(evento_a(), 2)
        self.assertEqual((um["id"], um["correlacao"]), (dois["id"], dois["correlacao"]))

    def test_11_rastro_e_correlacao(self):
        evento = self.canonico(evento_a(correlacao="c-1", traceparent=RASTRO))
        self.assertEqual(evento["correlacao"], "c-1")
        self.assertEqual(evento["traceparent"][:36], RASTRO[:36])
        self.assertNotEqual(evento["traceparent"], RASTRO)
        for invalido in ("x", "00-" + "0" * 32 + RASTRO[35:], RASTRO + "\n", 5):
            novo = self.canonico(evento_a(traceparent=invalido))["traceparent"]
            self.assertTrue(re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", novo))
            self.assertNotIn("0" * 32, novo)

    def test_11_correlacao_e_subject_de_tipo_errado_sao_ignorados(self):
        entrada = {**configuracao()["entradas"][0], "assunto": None}
        for errado in ({"a": 1}, ["x"], 5, True, ""):
            with self.subTest(errado=errado):
                evento = carimbo.canonico(evento_a(correlacao=errado, subject=errado), 1, entrada, "x", AGORA, AGORA)
                self.assertEqual(evento["correlacao"], "e88328ac-f55f-5a3e-a649-69c9c54f9c3c")
                self.assertNotIn("subject", evento)

    def test_12_evento_de_saida(self):
        canonico = {**self.canonico(evento_a()), "duplicidadeverificada": False}
        saida = carimbo.saida(canonico, {"r": 1}, "exemplo.x.feito.v1", "produto-exemplo", AGORA)
        for campo in ("subject", "correlacao", "origemtopico", "origemid", "duplicidadeverificada"):
            self.assertEqual(saida[campo], canonico[campo])
        self.assertEqual((saida["type"], saida["data"]), ("exemplo.x.feito.v1", {"r": 1}))
        self.assertNotIn("recebidoem", saida)
        self.assertNotIn("entregas", saida)

    def test_assunto_ausente_ou_nao_textual_usa_o_da_origem(self):
        entrada = {**configuracao()["entradas"][0], "assunto": "$.pedido"}
        evento = carimbo.canonico(evento_a(subject="s"), 1, entrada, "x", AGORA, AGORA)
        self.assertEqual(evento["subject"], "s")
