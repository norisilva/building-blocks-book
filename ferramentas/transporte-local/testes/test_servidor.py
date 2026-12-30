import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from testes.processo import PASTA, Processo, ambiente, evento
from transporte_local import VERSAO

URN = "urn:ferramenta:transporte-local:erro:"


class TesteServidor(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.dados = pasta.name
        self.processo = Processo(self.dados)
        self.addCleanup(lambda: self.processo.encerrar())
        self.pedir = self.processo.pedir

    def assinar(self, topico="t", assinatura="a", **corpo):
        return self.pedir("PUT", f"/v1/topicos/{topico}/assinaturas/{assinatura}", corpo)

    def publicar(self, corpo, topico="t"):
        return self.pedir("POST", f"/v1/topicos/{topico}/mensagens", corpo)

    def ler(self, topico="t", assinatura="a", **corpo):
        return self.pedir("POST", f"/v1/topicos/{topico}/assinaturas/{assinatura}/leituras", corpo)

    def conferir_erro(self, resposta, status, codigo):
        self.assertEqual((resposta[0], resposta[1]["type"], resposta[2]),
                         (status, URN + codigo, "application/problem+json"))
        self.assertEqual(resposta[1]["status"], status)
        self.assertNotIn("sigiloso", json.dumps(resposta[1]))

    def test_c1_c2_c4_anuncio_saude_e_log(self):
        self.assertEqual(self.processo.anuncio["bloco"], "transporte-local")
        self.assertIsInstance(self.processo.porta, int)
        status, saude, _ = self.pedir("GET", "/saude")
        self.assertEqual((status, saude["estado"], saude["pronto"]), (200, "ok", True))
        with socket.create_connection(("127.0.0.1", self.processo.porta)) as conexao:
            conexao.sendall(b"lixo\r\n\r\n")
            conexao.recv(1024)
        self.pedir("GET", "/nada")
        self.processo.encerrar()
        for linha in self.processo.linhas:
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(json.loads(linha)))

    def test_c3_porta_ocupada_encerra_com_3(self):
        with tempfile.TemporaryDirectory() as dados:
            segundo = subprocess.run([sys.executable, "-m", "transporte_local"], cwd=PASTA, timeout=20,
                                     env=ambiente(dados, self.processo.porta), capture_output=True, text=True)
        self.assertEqual(segundo.returncode, 3)
        self.assertEqual(json.loads(segundo.stderr)["nivel"], "erro")

    def test_porta_invalida_encerra_com_2(self):
        for porta in ("abc", "70000"):
            resultado = subprocess.run([sys.executable, "-m", "transporte_local"], cwd=PASTA, timeout=20,
                                       env=ambiente(self.dados, porta), capture_output=True, text=True)
            self.assertEqual(resultado.returncode, 2)
            self.assertIn("TRANSPORTE_PORTA", json.loads(resultado.stderr)["mensagem"])

    def test_01_e_06_publicar_conta_assinaturas_e_so_entrega_as_novas(self):
        self.assertEqual(self.publicar(evento("antes"))[:2],
                         (202, {"topico": "t", "posicao": 1, "assinaturas": 0}))
        self.assinar()
        self.assertEqual(self.publicar(evento("depois"))[1]["assinaturas"], 1)
        self.assertEqual([m["evento"]["id"] for m in self.ler()[1]["mensagens"]], ["depois"])

    def test_02_e_21_corpo_invalido(self):
        for corpo in (b"{sigiloso", b"\xff", b"", b'{"a": NaN}', b'{"a": "\\ud800"}', b"[" * 100000):
            self.conferir_erro(self.publicar(corpo), 400, "corpo-malformado")
        for campo in ("specversion", "id", "source", "type"):
            incompleto = evento(data="sigiloso")
            del incompleto[campo]
            self.conferir_erro(self.publicar(incompleto), 400, "evento-invalido")
        self.conferir_erro(self.publicar(["sigiloso"]), 400, "evento-invalido")

    def test_03_corpo_grande_nao_grava(self):
        limite = 256 * 1024
        base = len(json.dumps(evento(data="")))
        self.assertEqual(self.publicar(evento(data="x" * (limite - base)))[0], 202)
        self.conferir_erro(self.publicar(evento(data="x" * (limite - base + 1))), 413, "corpo-grande")
        self.assertEqual(self.pedir("GET", "/v1/topicos")[1]["topicos"][0]["mensagens"], 1)

    def test_04_nome_invalido(self):
        self.conferir_erro(self.publicar(evento(), topico="Maiusculo"), 400, "nome-invalido")
        self.conferir_erro(self.assinar(assinatura="a_b"), 400, "nome-invalido")
        self.conferir_erro(self.assinar(assinatura="a%0A"), 400, "nome-invalido")

    def test_05_assinar(self):
        padrao = {"max_entregas": 5, "visibilidade_segundos": 30}
        self.assertEqual(self.pedir("PUT", "/v1/topicos/t/assinaturas/a")[:2], (201, padrao))
        novos = {"max_entregas": 2, "visibilidade_segundos": 0.5}
        self.assertEqual(self.assinar(**novos)[:2], (200, novos))
        for errado in ({"max_entregas": 0}, {"max_entregas": 1.5}, {"max_entregas": True},
                       {"visibilidade_segundos": 0.05}, {"visibilidade_segundos": "1"}):
            self.conferir_erro(self.assinar(**errado), 422, "parametro-invalido")

    def test_07_e_08_cada_assinatura_recebe_copia_e_max_limita(self):
        self.assinar(assinatura="a")
        self.assinar(assinatura="b")
        enviados = [evento(f"e-{n}", data={"n": n}) for n in range(3)]
        for enviado in enviados:
            self.publicar(enviado)
        for assinatura in ("a", "b"):
            lote = self.ler(assinatura=assinatura, max=2)[1]["mensagens"]
            self.assertEqual([m["evento"] for m in lote], enviados[:2])
            self.assertEqual([m["entregas"] for m in lote], [1, 1])

    def test_11_a_16_confirmar_rejeitar_listar_e_reenviar(self):
        base = "/v1/topicos/t/assinaturas/a"
        self.assinar()
        self.publicar(evento("e-1"))
        self.publicar(evento("e-2"))
        um, dois = (m["recibo"] for m in self.ler()[1]["mensagens"])
        self.assertEqual(self.pedir("POST", base + "/confirmacoes", {"recibos": [um, "x"]})[:2],
                         (200, {"confirmados": [um], "desconhecidos": ["x"]}))
        rejeicao = {"recibos": [dois], "definitivo": True, "motivo": "formato"}
        self.assertEqual(self.pedir("POST", base + "/rejeicoes", rejeicao)[:2],
                         (200, {"rejeitados": [dois], "desconhecidos": []}))
        morta = self.pedir("GET", base + "/mortas?max=5")[1]["mortas"][0]
        self.assertEqual((morta["posicao"], morta["motivo"], morta["evento"]), (2, "formato", evento("e-2")))
        self.assertEqual(self.pedir("POST", base + "/mortas/2/reenvio")[:2], (204, None))
        self.conferir_erro(self.pedir("POST", base + "/mortas/2/reenvio"), 404, "nao-encontrado")
        self.assertEqual(self.ler()[1]["mensagens"][0]["entregas"], 1)

    def test_parametros_invalidos_respondem_422(self):
        base = "/v1/topicos/t/assinaturas/a"
        self.assinar()
        casos = [("POST", "/leituras", {"max": 101}), ("POST", "/leituras", {"espera_segundos": 21}),
                 ("POST", "/confirmacoes", {}), ("POST", "/confirmacoes", {"recibos": [1]}),
                 ("POST", "/rejeicoes", {"recibos": ["r"], "atraso_segundos": -1}),
                 ("POST", "/rejeicoes", {"recibos": ["r"], "definitivo": "sim"}),
                 ("POST", "/rejeicoes", {"recibos": ["r"], "motivo": "x" * 201}),
                 ("GET", "/mortas?max=0", None)]
        for metodo, rota, corpo in casos:
            with self.subTest(rota=rota, corpo=corpo):
                self.conferir_erro(self.pedir(metodo, base + rota, corpo), 422, "parametro-invalido")

    def test_17_assinatura_inexistente(self):
        self.conferir_erro(self.ler(), 404, "nao-encontrado")

    def test_18_leitura_espera_e_devolve_assim_que_chega(self):
        self.assinar()
        inicio = time.monotonic()
        self.assertEqual(self.ler(espera_segundos=0.4)[1], {"mensagens": []})
        self.assertGreaterEqual(time.monotonic() - inicio, 0.35)
        atraso = threading.Timer(0.3, self.publicar, [evento()])
        atraso.start()
        self.addCleanup(atraso.join)
        inicio = time.monotonic()
        self.assertEqual(len(self.ler(espera_segundos=10)[1]["mensagens"]), 1)
        self.assertLess(time.monotonic() - inicio, 5)

    def test_leitor_que_desiste_durante_a_espera_nao_consome_entrega(self):
        self.assinar()
        corpo = b'{"espera_segundos": 10}'
        with socket.create_connection(("127.0.0.1", self.processo.porta)) as conexao:
            conexao.sendall(b"POST /v1/topicos/t/assinaturas/a/leituras HTTP/1.1\r\nHost: x\r\n"
                            b"Content-Length: %d\r\n\r\n%s" % (len(corpo), corpo))
            time.sleep(0.2)
        time.sleep(0.3)
        self.publicar(evento())
        self.assertEqual(self.ler(espera_segundos=1)[1]["mensagens"][0]["entregas"], 1)

    def test_conexao_que_cai_no_envio_da_resposta_nao_consome_entrega(self):
        self.assinar()
        for numero in range(60):
            self.publicar(evento(f"e-{numero}", data="x" * 200_000))
        corpo = b'{"max": 100}'
        with socket.socket() as conexao:
            conexao.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            conexao.connect(("127.0.0.1", self.processo.porta))
            conexao.sendall(b"POST /v1/topicos/t/assinaturas/a/leituras HTTP/1.1\r\nHost: x\r\n"
                            b"Content-Length: %d\r\n\r\n%s" % (len(corpo), corpo))
            conexao.recv(1)
        mensagens = self.ler(max=1, espera_segundos=5)[1]["mensagens"]
        self.assertEqual([m["entregas"] for m in mensagens], [1])

    def test_arquivo_apagado_exige_assinar_de_novo(self):
        self.assinar()
        self.publicar(evento())
        self.processo.encerrar()
        (Path(self.dados) / "transporte.sqlite").unlink()
        self.processo = Processo(self.dados)
        self.pedir = self.processo.pedir
        self.conferir_erro(self.ler(), 404, "nao-encontrado")
        self.assertEqual(self.assinar()[0], 201)
        self.assertEqual(self.ler()[1], {"mensagens": []})

    def test_19_reiniciar_preserva_estado(self):
        self.assinar()
        self.publicar(evento("morta"))
        recibo = self.ler()[1]["mensagens"][0]["recibo"]
        self.pedir("POST", "/v1/topicos/t/assinaturas/a/rejeicoes", {"recibos": [recibo], "definitivo": True})
        self.publicar(evento("pendente"))
        self.processo.encerrar()
        self.processo = Processo(self.dados)
        self.pedir = self.processo.pedir
        self.assertEqual(self.pedir("GET", "/saude")[1]["contadores"], {"publicadas": 0, "mortas": 1})
        self.assertEqual(self.ler()[1]["mensagens"][0]["evento"]["id"], "pendente")

    def test_20_saude_e_topicos(self):
        self.assinar()
        self.publicar(evento())
        contagem = {"assinatura": "a", "pendentes": 1, "em_processamento": 0, "mortas": 0}
        self.assertEqual(self.pedir("GET", "/saude")[:2], (200, {
            "bloco": "transporte-local", "versao": VERSAO, "estado": "ok", "pronto": True,
            "contadores": {"publicadas": 1, "mortas": 0}, "assinaturas": [{"topico": "t", **contagem}]}))
        self.publicar(evento(), topico="sem-leitor")
        self.assertEqual(self.pedir("GET", "/v1/topicos")[1], {"topicos": [
            {"topico": "sem-leitor", "mensagens": 1, "assinaturas": []},
            {"topico": "t", "mensagens": 1, "assinaturas": [contagem]}]})

    def test_21_rota_e_metodo_desconhecidos(self):
        self.conferir_erro(self.pedir("GET", "/nada"), 404, "nao-encontrado")
        self.conferir_erro(self.pedir("DELETE", "/v1/topicos"), 405, "metodo-nao-permitido")

    def test_22_e_c5_texto_acentuado(self):
        self.assinar()
        enviado = evento(data={"texto": "ação, coração, ¿€ 日本"})
        self.publicar(enviado)
        self.assertEqual(self.ler()[1]["mensagens"][0]["evento"], enviado)

    def test_23_vinte_publicacoes_simultaneas(self):
        with ThreadPoolExecutor(20) as executor:
            respostas = list(executor.map(lambda n: self.publicar(evento(f"e-{n}")), range(20)))
        self.assertEqual({r[0] for r in respostas}, {202})
        self.assertEqual({r[1]["posicao"] for r in respostas}, set(range(1, 21)))

    def test_arquivo_travado_responde_500_e_se_recupera(self):
        outro = sqlite3.connect(Path(self.dados) / "transporte.sqlite", isolation_level=None)
        self.addCleanup(outro.close)
        outro.execute("BEGIN EXCLUSIVE")
        self.conferir_erro(self.publicar(evento()), 500, "falha-interna")
        status, saude, _ = self.pedir("GET", "/saude")
        self.assertEqual((status, saude["estado"]), (503, "indisponivel"))
        outro.execute("ROLLBACK")
        self.assertEqual(self.publicar(evento())[1]["posicao"], 1)
        self.assertEqual(self.pedir("GET", "/saude")[1]["estado"], "ok")
