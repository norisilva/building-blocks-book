import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from testes.apoio import evento, montar_pasta
from testes.transporte_falso import TransporteFalso

RAIZ = Path(__file__).resolve().parents[1]
PRAZO = 15


class TesteProcesso(unittest.TestCase):
    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        self.pasta = temporaria.name
        self.linhas = []

    def iniciar(self, caminho, porta=0):
        ambiente = {k: v for k, v in os.environ.items() if k != "TRANSPORTE_URL"}
        processo = subprocess.Popen(
            [sys.executable, "-m", "comunicacao", "--config", str(caminho)], cwd=RAIZ,
            env={**ambiente, "COMUNICACAO_PORTA": str(porta)}, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.encerrar, processo)
        return processo

    def encerrar(self, processo):
        processo.kill()
        processo.wait()
        processo.stderr.close()

    def porta_anunciada(self, processo):
        fila = queue.Queue()

        def ler():
            for linha in processo.stderr:
                self.linhas.append(linha)
                fila.put(json.loads(linha))

        leitor = threading.Thread(target=ler, daemon=True)
        leitor.start()
        self.addCleanup(leitor.join, PRAZO)
        self.addCleanup(processo.kill)
        while (linha := fila.get(timeout=PRAZO))["mensagem"] != "escutando":
            pass
        return linha["porta"]

    def saude(self, porta):
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/saude", timeout=5) as resposta:
            return json.load(resposta)

    def esperar(self, condicao):
        limite = time.monotonic() + PRAZO
        while not condicao():
            self.assertLess(time.monotonic(), limite, "condição não atendida no prazo")
            time.sleep(0.05)

    def test_c1_c2_c4_c5_25_26_fluxo_com_o_processo_de_pe(self):
        falso = TransporteFalso()
        self.addCleanup(falso.encerrar)
        porta = self.porta_anunciada(self.iniciar(montar_pasta(self.pasta, falso.url)))
        falso.entregar(evento(), evento(data={"decisao": "recusado", "contato": {"telefone": "+000000001"}}))
        self.esperar(lambda: self.saude(porta)["contadores"]["definitivos"] == 1)
        saude = self.saude(porta)
        self.assertEqual((saude["bloco"], saude["versao"], saude["estado"], saude["pronto"]),
                         ("comunicacao", "1.0.2", "ok", True))
        self.assertEqual(saude["dependencias"], {"transporte": "ok"})
        self.assertEqual(saude["modelos"], {"analise-recusada": "1.2.0", "analise-aceita": "1.2.0"})
        self.assertEqual(saude["contadores"], {
            "lidos": 2, "confirmados": 1, "publicados": 2, "sem_regra": 0, "sem_destinatario": 0,
            "rejeitados": 0, "definitivos": 1, "sem_assinante": 0})
        self.assertEqual(falso.publicados[0]["data"]["corpo"], "Análise pedido-0001 não aprovada.")
        for linha in self.linhas:
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, json.loads(linha).keys())
        for dado in ("+000000001", "pessoa@example.com", "pedido-0001", "aprovada"):
            self.assertNotIn(dado, "".join(self.linhas))

    def test_16_transporte_fora_do_ar_ao_iniciar(self):
        reserva = TransporteFalso()
        reserva.encerrar()
        porta = self.porta_anunciada(self.iniciar(montar_pasta(self.pasta, reserva.url)))
        saude = self.saude(porta)
        self.assertEqual((saude["estado"], saude["pronto"]), ("degradado", False))
        self.esperar(lambda: self.saude(porta)["dependencias"] == {"transporte": "indisponivel"})
        falso = TransporteFalso(reserva.porta)
        self.addCleanup(falso.encerrar)
        self.esperar(lambda: self.saude(porta)["estado"] == "ok")
        self.assertEqual(falso.operacoes[0], "assinar")

    def test_c3_porta_ocupada(self):
        caminho = montar_pasta(self.pasta)
        porta = self.porta_anunciada(self.iniciar(caminho))
        segundo = self.iniciar(caminho, porta)
        self.assertEqual(segundo.wait(PRAZO), 3)
        self.assertEqual(json.loads(segundo.stderr.read())["nivel"], "erro")

    def test_22_23_configuracao_invalida_encerra_com_2(self):
        processo = self.iniciar(montar_pasta(self.pasta, regras=[{"modelo": "nao-existe", "canais": ["sms"]}]))
        self.assertEqual(processo.wait(PRAZO), 2)
        self.assertIn("nao-existe", json.loads(processo.stderr.read())["mensagem"])

    def test_23_endereco_do_transporte_invalido_encerra_com_2(self):
        processo = self.iniciar(montar_pasta(self.pasta, "http://["))
        self.assertEqual(processo.wait(PRAZO), 2)
        self.assertIn("transporte.url", json.loads(processo.stderr.read())["mensagem"])


if __name__ == "__main__":
    unittest.main()
