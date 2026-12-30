import json
import tempfile
import unittest
from pathlib import Path

from idempotencia.__main__ import ler_versao
from testes.apoio import PASTA_DO_BLOCO, Cliente, Processo


class TesteDoProcesso(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.dados = Path(pasta.name) / "dados"

    def subir(self, **opcoes):
        processo = Processo(self.dados, **opcoes)
        self.addCleanup(processo.encerrar)
        return processo

    def test_C1_C2_anuncia_a_porta_e_responde_saude(self):
        processo = self.subir()
        anuncio = json.loads(processo.linhas[-1])
        self.assertEqual(anuncio["host"], "127.0.0.1")
        self.assertEqual(anuncio["bloco"], "idempotencia")
        saude = Cliente(processo.porta).pedir("GET", "/saude")
        self.assertEqual(saude.status, 200)
        self.assertIs(saude.json["pronto"], True)
        descritor = json.loads((PASTA_DO_BLOCO / "bloco.json").read_text(encoding="utf-8"))
        self.assertEqual(saude.json["versao"], descritor["versao"])

    def test_C3_porta_ocupada_encerra_com_3(self):
        primeiro = self.subir()
        segundo = self.subir(porta=primeiro.porta)
        self.assertIsNone(segundo.porta)
        self.assertEqual(segundo.esperar_codigo(), 3)

    def test_C4_20_log_em_json_sem_chave_nem_dono(self):
        processo = self.subir()
        cliente = Cliente(processo.porta)
        chave = "app:documento-de-alguem"
        dono = cliente.reservar(chave).json["dono"]
        cliente.reservar(chave)
        cliente.concluir(chave, dono)
        cliente.liberar(chave, dono)
        cliente.pedir("PATCH", f"/v1/chaves/{chave}")
        processo.encerrar()
        self.assertGreater(len(processo.linhas), 2)
        for linha in processo.linhas:
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(json.loads(linha)))
            self.assertNotIn(chave, linha)
            self.assertNotIn(dono, linha)

    def test_C5_descritor_com_marca_de_ordem_de_bytes(self):
        self.dados.mkdir()
        descritor = self.dados / "bloco.json"
        descritor.write_text('{"versao": "1.2.3"}', encoding="utf-8-sig")
        self.assertEqual(ler_versao(descritor), "1.2.3")

    def test_porta_invalida_encerra_com_2(self):
        for porta in ("abc", 70000, "9" * 5000):
            with self.subTest(porta=porta):
                processo = self.subir(porta=porta)
                self.assertEqual(processo.esperar_codigo(), 2)
                self.assertIn("IDEMPOTENCIA_PORTA", processo.linhas[-1])

    def test_dados_que_nao_abrem_encerram_com_2(self):
        self.dados.write_text("arquivo no lugar da pasta", encoding="utf-8")
        processo = self.subir()
        self.assertEqual(processo.esperar_codigo(), 2)
        self.assertIn("IDEMPOTENCIA_DADOS", processo.linhas[-1])

    def test_16_estado_sobrevive_ao_reinicio(self):
        primeiro = self.subir()
        cliente = Cliente(primeiro.porta)
        cliente.concluir("app:1", cliente.reservar("app:1").json["dono"])
        dono = cliente.reservar("app:2").json["dono"]
        primeiro.encerrar()

        cliente = Cliente(self.subir().porta)
        self.assertEqual(cliente.reservar("app:1").status, 200)
        self.assertEqual(cliente.reservar("app:2").status, 409)
        self.assertEqual(cliente.concluir("app:2", dono).status, 204)


if __name__ == "__main__":
    unittest.main()
