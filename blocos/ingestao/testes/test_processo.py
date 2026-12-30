import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

from testes.exemplos import configuracao, evento_a
from testes.substitutos import IdempotenciaFalsa, ProdutoFalso, TransporteFalso

PASTA = Path(__file__).resolve().parents[1]


class Processo(unittest.TestCase):
    def setUp(self):
        self.leitores = {}
        self.codificacao = "utf-8"
        self.transporte, self.produto = TransporteFalso(), ProdutoFalso()
        self.addCleanup(self.transporte.fechar)
        self.addCleanup(self.produto.fechar)
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.arquivo = Path(pasta.name, "configuracao.json")
        self.dados = configuracao(self.transporte.url, self.produto.url)

    def subir(self, porta="0"):
        self.arquivo.write_text(json.dumps(self.dados, ensure_ascii=False), encoding=self.codificacao)
        ambiente = {k: v for k, v in os.environ.items() if k != "TRANSPORTE_URL" and not k.startswith("INGESTAO_")}
        ambiente["INGESTAO_PORTA"] = str(porta)
        processo = subprocess.Popen(
            [sys.executable, "-m", "ingestao", "--config", str(self.arquivo)],
            cwd=PASTA, env=ambiente, stderr=subprocess.PIPE, encoding="utf-8")
        self.addCleanup(self._encerrar, processo)
        return processo

    def _encerrar(self, processo):
        processo.kill()
        processo.wait()
        if processo.pid in self.leitores:
            self.leitores[processo.pid].join(5)
        processo.stderr.close()

    def anunciar(self, processo):
        linhas = []
        for linha in processo.stderr:
            linhas.append(json.loads(linha))
            if linhas[-1]["mensagem"] == "escutando":
                leitor = threading.Thread(target=lambda: linhas.extend(map(json.loads, processo.stderr)), daemon=True)
                leitor.start()
                self.leitores[processo.pid] = leitor
                return linhas[-1]["porta"], linhas
        self.fail("o processo encerrou sem anunciar a porta")

    @staticmethod
    def saude(porta):
        with urlopen(f"http://127.0.0.1:{porta}/saude", timeout=5) as resposta:
            return json.load(resposta)

    def esperar(self, condicao):
        limite = time.monotonic() + 10
        while not condicao():
            self.assertLess(time.monotonic(), limite, "condição não alcançada")
            time.sleep(0.02)

    def test_C1_C2_C4_38_fluxo_com_o_processo_de_pe(self):
        self.transporte.colocar("pedidos.canal-a", evento_a())
        porta, linhas = self.anunciar(self.subir())
        self.esperar(lambda: self.saude(porta)["contadores"]["confirmados"] == 1)
        saude = self.saude(porta)
        self.assertEqual((saude["bloco"], saude["estado"], saude["pronto"]), ("ingestao", "ok", True))
        self.assertEqual(saude["versao"], json.loads((PASTA / "bloco.json").read_text("utf-8"))["versao"])
        self.assertEqual(saude["dependencias"], {"transporte": "ok", "destino": "ok"})
        self.assertEqual(set(saude["contadores"]), {
            "lidos", "confirmados", "entregues", "publicados", "rejeitados", "definitivos", "sem_assinante", "duplicados"})
        self.assertEqual(len(self.transporte.publicados), 1)
        for linha in linhas:
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(linha))

    def test_C5_acento_entra_e_sai_igual(self):
        self.codificacao = "utf-8-sig"
        self.dados["entradas"][0]["mapa"]["canal_origem"] = {"$constante": "ação"}
        self.produto.resposta = (200, {"resultado": "não"}, {})
        self.transporte.colocar("pedidos.canal-a", evento_a())
        self.anunciar(self.subir())
        self.esperar(lambda: self.transporte.confirmados)
        self.assertEqual(self.produto.eventos[0]["data"]["canal_origem"], "ação")
        self.assertEqual(self.transporte.publicados[0][1]["data"], {"resultado": "não"})

    def test_38_saude_com_idempotencia(self):
        chaves = IdempotenciaFalsa()
        self.addCleanup(chaves.fechar)
        self.dados["idempotencia"] = {"url": chaves.url}
        porta, _ = self.anunciar(self.subir())
        self.assertEqual(set(self.saude(porta)["dependencias"]), {"transporte", "destino", "idempotencia"})

    def test_exemplo_de_configuracao_e_aceito(self):
        self.dados = json.loads((PASTA / "exemplos" / "configuracao.json").read_text(encoding="utf-8-sig"))
        self.dados["transporte"]["url"] = self.transporte.url
        self.transporte.colocar("pedidos.canal-a", evento_a())
        self.dados["destino"] = {"url": self.produto.url + "/v1/eventos"}
        porta, _ = self.anunciar(self.subir())
        self.esperar(lambda: self.saude(porta)["contadores"]["confirmados"] == 1)

    def test_14_transporte_fora_ao_iniciar(self):
        self.transporte.fora_do_ar = True
        porta, _ = self.anunciar(self.subir())
        self.esperar(lambda: self.saude(porta)["dependencias"]["transporte"] == "indisponivel")
        saude = self.saude(porta)
        self.assertEqual((saude["estado"], saude["pronto"]), ("degradado", False))
        self.transporte.fora_do_ar = False
        self.esperar(lambda: self.saude(porta)["estado"] == "ok")
        self.assertTrue(self.saude(porta)["pronto"])

    def test_C3_porta_ocupada(self):
        porta, _ = self.anunciar(self.subir())
        self.assertEqual(self.subir(porta).wait(10), 3)

    def test_34_configuracao_invalida_encerra_com_2(self):
        del self.dados["assinatura"]
        processo = self.subir()
        self.assertEqual(processo.wait(10), 2)
        self.assertIn("assinatura", json.loads(processo.stderr.read())["mensagem"])
