import json
import unittest

from distribuidor.configuracao import ErroDeConfiguracao, carregar, validar
from testes.apoio import PASTA, configuracao, destino


class TesteConfiguracao(unittest.TestCase):
    def test_16_invalidas_citam_o_campo(self):
        def com_mapa(valor):
            return configuracao(destino("a", mapa={"x": valor}))

        sem_mapa = destino("a")
        del sem_mapa["mapa"]
        casos = [
            ("destinos", configuracao(destinos=[])),
            ("destinos[1].nome", configuracao(destino("a"), destino("a", topico="outro"))),
            ("destinos[0].mapa", configuracao(sem_mapa)),
            ("destinos[0].topico", configuracao(destino("a", topico="analises.decididas"))),
            ("destinos[0].mapa.x", com_mapa("solto")),
            ("destinos[0].mapa.x", com_mapa(7)),
            ("destinos[0].mapa.x", com_mapa({})),
            ("destinos[0].mapa.x.$padrao", com_mapa({"$caminho": "$.a"})),
            ("destinos[0].mapa.x.$outra", com_mapa({"$outra": 1})),
            ("destinos[0].mapa.x.y", com_mapa({"y": "$"})),
            ("destinos[0].quando.igual", configuracao(destino("a", quando={"caminho": "$.a"}))),
            ("destinos[0].sem_assinante", configuracao(destino("a", sem_assinante="talvez"))),
            ("surpresa", configuracao(surpresa=1)),
            ("leitura.max", configuracao(leitura={"max": True})),
            ("pausa.inicial_segundos", configuracao(pausa={"inicial_segundos": 61})),
            ("pausa.maxima_segundos", configuracao(pausa={"maxima_segundos": 7200})),
            ("transporte.url", configuracao(transporte={"url": "ftp://x"})),
            ("transporte.url", configuracao(transporte={"url": "http://a:xx"})),
            ("transporte.url", configuracao(transporte={"url": "http://a:0"})),
            ("transporte.url", configuracao(transporte={"url": "http://a:70000"})),
            ("transporte.url", configuracao(transporte={"url": "http://a b"})),
            ("assinatura", configuracao(assinatura="Com Espaço")),
        ]
        for campo, config in casos:
            with self.subTest(campo=campo), self.assertRaises(ErroDeConfiguracao) as erro:
                validar(config)
            self.assertIn(campo + ":", str(erro.exception))

    def test_16_limite_da_pausa_e_o_do_contrato(self):
        esquema = json.loads((PASTA / "contrato" / "configuracao.schema.json").read_text("utf-8"))
        for campo, regra in esquema["$defs"]["pausa"]["properties"].items():
            with self.subTest(campo=campo):
                self.assertEqual((regra["exclusiveMinimum"], regra.get("maximum")), (0, 3600))
                for valor in (0, 3600.5):
                    with self.assertRaisesRegex(ErroDeConfiguracao, "maior que 0 e ate 3600"):
                        validar(configuracao(pausa={campo: valor}))
        limite = {"inicial_segundos": 3600, "maxima_segundos": 3600}
        self.assertEqual(validar(configuracao(pausa=limite))["pausa"], limite)

    def test_16_padroes_sem_transporte(self):
        config = configuracao()
        del config["leitura"], config["pausa"]
        pronta = validar(config)
        self.assertEqual(pronta["transporte"], {
            "url": "http://127.0.0.1:8090", "max_entregas": 5, "visibilidade_segundos": 30})
        self.assertEqual(pronta["leitura"], {"max": 10, "espera_segundos": 5})
        self.assertEqual(pronta["pausa"], {"inicial_segundos": 2, "maxima_segundos": 60})
        self.assertEqual(pronta["destinos"][0]["sem_assinante"], "recusar")

    def test_exemplo_e_valido(self):
        self.assertEqual(len(carregar(PASTA / "exemplos" / "configuracao.json")["destinos"]), 2)
