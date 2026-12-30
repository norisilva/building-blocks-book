import unittest

from distribuidor.mapa import CaminhoAusente, montar, satisfaz

EVENTO = {"time": "2030-01-15T12:00:00Z", "data": {"a": {"b": 1}, "nulo": None, "texto": "1"}}


class TesteMapa(unittest.TestCase):
    def test_09_quatro_formas(self):
        mapa = {
            "obrigatorio": "$.a.b",
            "opcional": {"$caminho": "$.falta", "$padrao": "x"},
            "presente_nulo": {"$caminho": "$.nulo", "$padrao": "x"},
            "fixo": {"$constante": "$.a.b"},
            "dentro": {"valor": "$.a", "fixo": {"$constante": [1, None]}},
        }
        self.assertEqual(montar(mapa, EVENTO), {
            "obrigatorio": 1, "opcional": "x", "presente_nulo": None, "fixo": "$.a.b",
            "dentro": {"valor": {"b": 1}, "fixo": [1, None]},
        })

    def test_08_caminho_do_envelope(self):
        self.assertEqual(montar({"quando": "@.time"}, EVENTO), {"quando": EVENTO["time"]})

    def test_10_obrigatorio_ausente_cita_o_caminho(self):
        for caminho in ("$.falta", "$.texto.b"):
            with self.subTest(caminho), self.assertRaises(CaminhoAusente) as erro:
                montar({"x": {"y": caminho}}, EVENTO)
            self.assertIn(caminho, str(erro.exception))

    def test_03_igualdade_com_tipo(self):
        casos = [("$.texto", "1", True), ("$.texto", 1, False), ("$.a.b", 1, True),
                 ("$.a.b", True, False), ("$.a", {"b": True}, False), ("$.a", {"b": 1}, True),
                 ("$.nulo", None, True), ("$.falta", None, False)]
        for caminho, valor, esperado in casos:
            with self.subTest(caminho=caminho, valor=valor):
                self.assertIs(satisfaz({"caminho": caminho, "igual": valor}, EVENTO), esperado)

    def test_03_sem_condicao_sempre_vale(self):
        self.assertTrue(satisfaz(None, EVENTO))
