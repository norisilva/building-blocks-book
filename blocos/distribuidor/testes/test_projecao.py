import unittest
from datetime import datetime, timezone

from distribuidor.projecao import ErroDeProjecao, identificador, projetar
from testes.apoio import RASTRO, configuracao, destino, evento

AGORA = datetime(2030, 1, 15, 12, 0, 5, tzinfo=timezone.utc)


def projetar_em(origem, config=None):
    return projetar(origem, config or configuracao(), AGORA, lambda tamanho: "ab" * tamanho)


class TesteProjecao(unittest.TestCase):
    def test_05_atributos_do_derivado(self):
        _, derivado = projetar_em(evento())[0]
        self.assertEqual(derivado, {
            "specversion": "1.0",
            "id": "b8ce8779-4660-5c0f-8807-7b700524c01d",
            "source": "urn:bloco:distribuidor:distribuidor-teste",
            "type": "exemplo.contabil.registrado.v1",
            "time": "2030-01-15T12:00:05Z",
            "subject": "pedido-0001",
            "datacontenttype": "application/json",
            "correlacao": "c-1",
            "traceparent": "00-0af7651916cd43dd8448eb211c80319c-abababababababab-01",
            "origemtopico": "analises.decididas",
            "origemid": "dde4ab37-1000-5804-8f09-54bc21b380cb",
            "data": {"referencia": "pedido-0001"},
        })

    def test_06_id_repete_por_origem_e_difere_por_destino(self):
        primeira, segunda = ([e["id"] for _, e in projetar_em(evento())] for _ in range(2))
        self.assertEqual(primeira, segunda)
        self.assertEqual(len(set(primeira)), 2)

    def test_07_correlacao_e_subject_ausentes(self):
        origem = evento(id="a-778", source="urn:sistema:canal-a", correlacao=..., subject=...)
        _, derivado = projetar_em(origem)[0]
        self.assertEqual(derivado["correlacao"], "e88328ac-f55f-5a3e-a649-69c9c54f9c3c")
        self.assertNotIn("subject", derivado)

    def test_07_rastro_invalido_vira_novo(self):
        novo = f"00-{'ab' * 16}-{'ab' * 8}-01"
        for rastro in (..., "x", 7, RASTRO.upper(), RASTRO + "\n", f"00-{'0' * 32}-{'1' * 16}-01",
                       f"00-{'1' * 32}-{'0' * 16}-01"):
            with self.subTest(rastro=rastro):
                self.assertEqual(projetar_em(evento(traceparent=rastro))[0][1]["traceparent"], novo)

    def test_07_duplicidadeverificada_copiada(self):
        _, derivado = projetar_em(evento(duplicidadeverificada=False))[0]
        self.assertIs(derivado["duplicidadeverificada"], False)

    def test_10_erro_cita_destino_e_caminho(self):
        config = configuracao(destino("contabil"), destino("analitico", mapa={"x": "$.falta"}))
        with self.assertRaisesRegex(ErroDeProjecao, r"analitico.*\$\.falta"):
            projetar_em(evento(), config)

    def test_evento_malformado(self):
        for origem in (None, evento(id=...), evento(source=7), evento(data=...), evento(data=[]),
                       evento(id="\ud800")):
            with self.subTest(origem=origem), self.assertRaises(ErroDeProjecao):
                projetar_em(origem)

    def test_06_valor_de_conferencia(self):
        self.assertEqual(
            identificador("projecao", "urn:bloco:ingestao:produto-exemplo",
                          "dde4ab37-1000-5804-8f09-54bc21b380cb", "contabil"),
            "b8ce8779-4660-5c0f-8807-7b700524c01d")
