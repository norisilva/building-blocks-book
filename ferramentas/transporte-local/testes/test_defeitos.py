"""Pedidos lentos ou incompletos, arquivo travado, evento no limite e falha inesperada."""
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
from unittest import mock

from testes.processo import PASTA, Processo, ambiente, evento, pedir_na_porta
from transporte_local.servidor import LIMITE_DE_NIVEIS, Atendimento, Servidor

ASSINATURA = "/v1/topicos/t/assinaturas/a"
MENSAGENS = "/v1/topicos/t/mensagens"


def codigo(resposta):
    return resposta[0], resposta[1]["type"].rpartition(":")[2]


def listas(niveis):
    return b"[" * niveis + b"]" * niveis


def corpo_com_data(data):
    return json.dumps(evento("fundo")).encode("utf-8")[:-1] + b', "data": ' + data + b"}"


class ComProcesso(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.dados = pasta.name
        self.processo = Processo(self.dados)
        self.addCleanup(self.processo.encerrar)
        self.pedir = self.processo.pedir


class TesteAninhamento(ComProcesso):
    def test_evento_aceito_sempre_pode_ser_lido(self):
        self.pedir("PUT", ASSINATURA)
        aceitos = 0
        for niveis in (LIMITE_DE_NIVEIS - 1, LIMITE_DE_NIVEIS, 900, 940, 960, 970, 975, 980, 982, 985, 9789):
            aceitos += self.pedir("POST", MENSAGENS, corpo_com_data(listas(niveis)))[0] == 202
        self.pedir("POST", MENSAGENS, evento("bom"))
        status, resposta, _ = self.pedir("POST", ASSINATURA + "/leituras", {"max": 100})
        self.assertEqual((status, aceitos), (200, 1))
        self.assertEqual([m["evento"]["id"] for m in resposta["mensagens"]], ["fundo", "bom"])

    def test_evento_fundo_demais_responde_400(self):
        resposta = self.pedir("POST", MENSAGENS, corpo_com_data(listas(LIMITE_DE_NIVEIS)))
        self.assertEqual(codigo(resposta), (400, "corpo-malformado"))


class TesteArquivoTravado(ComProcesso):
    def setUp(self):
        super().setUp()
        self.outro = sqlite3.connect(Path(self.dados) / "transporte.sqlite", isolation_level=None)
        self.addCleanup(self.outro.close)

    def test_saude_percebe_trava_de_escrita(self):
        self.outro.execute("BEGIN IMMEDIATE")
        self.assertEqual(codigo(self.pedir("POST", MENSAGENS, evento())), (500, "falha-interna"))
        status, saude, _ = self.pedir("GET", "/saude")
        self.assertEqual((status, saude["estado"]), (503, "indisponivel"))
        self.outro.execute("ROLLBACK")
        self.assertEqual(self.pedir("GET", "/saude")[0], 200)

    def test_pedidos_simultaneos_nao_somam_as_esperas(self):
        self.outro.execute("BEGIN IMMEDIATE")

        def publicar(_):
            inicio = time.monotonic()
            return self.pedir("POST", MENSAGENS, evento())[0], time.monotonic() - inicio

        with ThreadPoolExecutor(12) as executor:
            respostas = list(executor.map(publicar, range(12)))
        self.assertEqual({status for status, _ in respostas}, {500})
        self.assertLess(max(duracao for _, duracao in respostas), 7)


class TesteEvento(ComProcesso):
    def test_atributos_opcionais_seguem_o_openapi(self):
        for atributo, valor in (("time", "ontem"), ("time", "2026-02-30T10:00:00Z"), ("time", "2026-01-02"),
                                ("recebidoem", 1), ("subject", 1), ("correlacao", None), ("traceparent", []),
                                ("datacontenttype", 1), ("origemid", 1), ("origemtopico", 1),
                                ("entregas", "1"), ("entregas", True), ("entregas", 1.5)):
            with self.subTest(atributo=atributo, valor=valor):
                resposta = self.pedir("POST", MENSAGENS, evento(**{atributo: valor}))
                self.assertEqual(codigo(resposta), (400, "evento-invalido"))
                self.assertIn(atributo, resposta[1]["detail"])

    def test_atributos_opcionais_validos_e_extensao_livre(self):
        for hora in ("2026-01-02T03:04:05Z", "2026-01-02T03:04:05.123456789-03:00", "2016-12-31T23:59:60Z"):
            completo = evento(time=hora, subject="s", correlacao="c", entregas=2, extensao=1)
            self.assertEqual(self.pedir("POST", MENSAGENS, completo)[0], 202)


class TesteCorpoIncompleto(ComProcesso):
    def test_corpo_mais_curto_que_o_anunciado_nao_troca_a_assinatura(self):
        parametros = {"max_entregas": 7, "visibilidade_segundos": 9}
        self.pedir("PUT", ASSINATURA, parametros)
        for parte in (b"", b"{}"):
            with socket.create_connection(("127.0.0.1", self.processo.porta), timeout=15) as conexao:
                conexao.sendall(b"PUT %s HTTP/1.1\r\nHost: x\r\nContent-Length: 20\r\n\r\n%s"
                                % (ASSINATURA.encode("ascii"), parte))
                conexao.shutdown(socket.SHUT_WR)
                self.assertIn(b" 400 ", conexao.makefile("rb").readline())
        with sqlite3.connect(Path(self.dados) / "transporte.sqlite") as sql:
            gravados = sql.execute("SELECT max_entregas, visibilidade FROM assinaturas").fetchone()
        sql.close()
        self.assertEqual(gravados, (7, 9))


class TesteArquivoCorrompido(unittest.TestCase):
    def test_encerra_com_1(self):
        with tempfile.TemporaryDirectory() as dados:
            (Path(dados) / "transporte.sqlite").write_bytes(b"isto nao e um banco" * 100)
            resultado = subprocess.run([sys.executable, "-m", "transporte_local"], cwd=PASTA, timeout=30,
                                       env=ambiente(dados), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(resultado.returncode, 1)
        self.assertEqual(json.loads(resultado.stderr)["nivel"], "erro")


class TesteNoMesmoProcesso(unittest.TestCase):
    """Usa um armazém falso para provocar o que o verdadeiro não provoca."""

    def setUp(self):
        self.armazem = mock.Mock()
        self.servidor = Servidor(("127.0.0.1", 0), self.armazem)
        self.porta = self.servidor.server_address[1]
        linha = threading.Thread(target=self.servidor.serve_forever, kwargs={"poll_interval": 0.05})
        linha.start()
        self.addCleanup(linha.join)
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)
        silencio = mock.patch("transporte_local.servidor.registrar")
        silencio.start()
        self.addCleanup(silencio.stop)

    def ler(self):
        return pedir_na_porta(self.porta, "POST", ASSINATURA + "/leituras")

    def test_falha_inesperada_na_leitura_responde_500(self):
        self.armazem.ler.side_effect = RecursionError
        self.assertEqual(codigo(self.ler()), (500, "falha-interna"))

    def test_resposta_que_nao_serializa_desfaz_a_leitura(self):
        self.armazem.ler.return_value = [{"recibo": "r-1", "evento": object()}]
        self.assertEqual(codigo(self.ler()), (500, "falha-interna"))
        self.armazem.desfazer_leitura.assert_called_once_with("t", "a", ["r-1"])

    def test_corpo_que_nao_termina_de_chegar_tem_prazo_total(self):
        with mock.patch.object(Atendimento, "prazo_do_corpo", 0.5), \
                socket.create_connection(("127.0.0.1", self.porta), timeout=15) as conexao:
            conexao.sendall(b"PUT %s HTTP/1.1\r\nHost: x\r\nContent-Length: 200\r\n\r\n"
                            % ASSINATURA.encode("ascii"))
            conexao.settimeout(0.1)
            resposta, fim = b"", time.monotonic() + 10
            while not resposta and time.monotonic() < fim:
                conexao.sendall(b" ")
                try:
                    resposta = conexao.recv(1024)
                except TimeoutError:
                    pass
        self.assertIn(b" 400 ", resposta.partition(b"\r\n")[0])
        self.armazem.assinar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
