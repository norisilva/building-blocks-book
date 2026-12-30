"""Testes das regras de desafio/REGRAS.md.

Rode de dentro desta pasta, com python -m unittest.
"""
import copy
import unittest

from decisao import Decisao, decidir


def pedido(valor_centavos, canal_origem="canal-a"):
    return {
        "identificador": "pedido-0001",
        "valor_centavos": valor_centavos,
        "canal_origem": canal_origem,
        "contato": {"email": "pessoa@example.com", "telefone": None},
    }


class TestDecidir(unittest.TestCase):
    def conferir(self, casos, esperada):
        for valor, canal in casos:
            with self.subTest(valor=valor, canal=canal):
                self.assertEqual(decidir(pedido(valor, canal)), esperada)

    def test_aceita_ate_o_limite_do_canal(self):
        casos = [(1, "canal-a"), (100_000, "canal-a"), (100_000, "canal-b"), (1, "canal-c"), (50_000, "canal-c")]
        self.conferir(casos, Decisao(aceito=True, motivo="dentro do limite"))

    def test_recusa_valor_zerado_em_qualquer_canal(self):
        casos = [(0, "canal-a"), (0, "canal-b"), (0, "canal-c")]
        self.conferir(casos, Decisao(aceito=False, motivo="valor zerado"))

    def test_limite_geral_vem_antes_do_limite_do_canal(self):
        casos = [(100_001, "canal-a"), (100_001, "canal-b"), (100_001, "canal-c")]
        self.conferir(casos, Decisao(aceito=False, motivo="valor acima do limite"))

    def test_recusa_canal_c_acima_do_limite_do_canal(self):
        casos = [(50_001, "canal-c"), (100_000, "canal-c")]
        self.conferir(casos, Decisao(aceito=False, motivo="valor acima do limite do canal"))

    def test_mesmo_pedido_leva_a_mesma_decisao_e_nao_e_alterado(self):
        recebido = pedido(12_500)
        original = copy.deepcopy(recebido)
        self.assertEqual(decidir(recebido), decidir(recebido))
        self.assertEqual(recebido, original)


if __name__ == "__main__":
    unittest.main()
