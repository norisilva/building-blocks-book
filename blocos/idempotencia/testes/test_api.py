import http.client
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from idempotencia.armazem import ArmazemSqlite
from idempotencia.servidor import Servidor
from testes.apoio import Cliente, Relogio, Resposta

PREFIXO_DE_ERRO = "urn:bloco:idempotencia:erro:"


class TesteDaApi(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.arquivo = Path(pasta.name) / "chaves.sqlite"
        self.relogio = Relogio()
        self.fatos = []
        servidor = Servidor(
            ("127.0.0.1", 0), ArmazemSqlite(self.arquivo, self.relogio), "9.9.9",
            lambda nivel, mensagem, **extras: self.fatos.append((nivel, mensagem, extras)),
        )
        linha = threading.Thread(target=servidor.serve_forever, args=(0.02,))
        linha.start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(linha.join)
        self.addCleanup(servidor.shutdown)
        self.cliente = Cliente(servidor.server_address[1])

    def confere_erro(self, resposta, status, codigo):
        self.assertEqual(resposta.status, status)
        self.assertEqual(resposta.cabecalhos["Content-Type"], "application/problem+json")
        self.assertEqual(resposta.json["type"], PREFIXO_DE_ERRO + codigo)
        self.assertEqual(resposta.json["status"], status)
        self.assertTrue(resposta.json["title"])
        self.assertTrue(resposta.json["detail"])

    def reservar_nova(self, chave="app:1", corpo=None):
        resposta = self.cliente.reservar(chave, corpo)
        self.assertEqual(resposta.status, 201)
        return resposta.json["dono"]

    def test_01_reservar_chave_nova(self):
        resposta = self.cliente.reservar("app:1")
        self.assertEqual(resposta.status, 201)
        self.assertEqual(resposta.cabecalhos["Content-Type"], "application/json")
        self.assertEqual(resposta.json["estado"], "em_andamento")
        self.assertTrue(resposta.json["dono"])
        self.assertRegex(resposta.json["expira_em"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_02_reservar_de_novo_da_409_com_retry_after(self):
        self.reservar_nova(corpo={"reserva_segundos": 10})
        self.relogio.avancar(2.5)
        resposta = self.cliente.reservar("app:1")
        self.assertEqual(resposta.status, 409)
        self.assertEqual(resposta.cabecalhos["Content-Type"], "application/json")
        self.assertEqual(set(resposta.json), {"estado", "expira_em"})
        self.assertEqual(resposta.json["estado"], "em_andamento")
        self.assertEqual(resposta.cabecalhos["Retry-After"], "8")

    def test_03_reserva_vencida_volta_a_ser_nova(self):
        primeiro = self.reservar_nova()
        self.relogio.avancar(60)
        self.assertNotEqual(self.reservar_nova(), primeiro)

    def test_04_concluir_e_reservar_depois(self):
        dono = self.reservar_nova()
        self.assertEqual(self.cliente.concluir("app:1", dono).status, 204)
        resposta = self.cliente.reservar("app:1")
        self.assertEqual(resposta.status, 200)
        self.assertEqual(set(resposta.json), {"estado", "expira_em"})
        self.assertEqual(resposta.json["estado"], "concluida")

    def test_05_concluir_inexistente_ou_vencida(self):
        self.confere_erro(self.cliente.concluir("app:1", "x"), 404, "nao-encontrada")
        dono = self.reservar_nova()
        self.relogio.avancar(61)
        self.confere_erro(self.cliente.concluir("app:1", dono), 404, "nao-encontrada")

    def test_06_validade_conta_da_conclusao(self):
        dono = self.reservar_nova(corpo={"reserva_segundos": 50, "validade_segundos": 100})
        self.relogio.avancar(40)
        self.cliente.concluir("app:1", dono)
        self.relogio.avancar(99)
        self.assertEqual(self.cliente.reservar("app:1").status, 200)
        self.relogio.avancar(1)
        self.reservar_nova()

    def test_07_liberar_e_reservar(self):
        dono = self.reservar_nova()
        self.assertEqual(self.cliente.liberar("app:1", dono).status, 204)
        self.reservar_nova()

    def test_08_liberar_inexistente_e_concluida(self):
        self.assertEqual(self.cliente.liberar("app:1", "x").status, 204)
        dono = self.reservar_nova()
        self.cliente.concluir("app:1", dono)
        self.confere_erro(self.cliente.liberar("app:1", dono), 409, "ja-concluida")

    def test_09_dono_diferente_ou_ausente(self):
        dono = self.reservar_nova()
        self.confere_erro(self.cliente.concluir("app:1", "outro"), 409, "dono-diferente")
        self.confere_erro(self.cliente.liberar("app:1", "outro"), 409, "dono-diferente")
        for corpo in (None, {}, {"dono": ""}, {"dono": 1}, []):
            with self.subTest(corpo=corpo):
                resposta = self.cliente.pedir("POST", "/v1/chaves/app:1/conclusao", corpo)
                self.confere_erro(resposta, 422, "dono-ausente")
        self.confere_erro(self.cliente.pedir("DELETE", "/v1/chaves/app:1"), 422, "dono-ausente")
        self.assertEqual(self.cliente.concluir("app:1", dono).status, 204)

    def test_conclusao_recusa_campo_desconhecido(self):
        dono = self.reservar_nova()
        resposta = self.cliente.pedir("POST", "/v1/chaves/app:1/conclusao", {"dono": dono, "outro": 1})
        self.confere_erro(resposta, 422, "corpo-malformado")
        self.assertEqual(self.cliente.consultar("app:1").json["estado"], "em_andamento")

    def test_10_quem_perdeu_o_prazo_nao_atinge_a_reserva_seguinte(self):
        dono_a = self.reservar_nova()
        self.relogio.avancar(60)
        dono_b = self.reservar_nova()
        self.confere_erro(self.cliente.concluir("app:1", dono_a), 409, "dono-diferente")
        self.confere_erro(self.cliente.liberar("app:1", dono_a), 409, "dono-diferente")
        self.assertEqual(self.cliente.reservar("app:1").status, 409)
        self.assertEqual(self.cliente.concluir("app:1", dono_b).status, 204)

    def test_11_concluir_duas_vezes(self):
        dono = self.reservar_nova()
        self.assertEqual(self.cliente.concluir("app:1", dono).status, 204)
        self.assertEqual(self.cliente.concluir("app:1", dono).status, 204)
        self.confere_erro(self.cliente.concluir("app:1", "outro"), 409, "dono-diferente")

    def test_12_consultar(self):
        self.confere_erro(self.cliente.consultar("app:1"), 404, "nao-encontrada")
        self.reservar_nova()
        resposta = self.cliente.consultar("app:1")
        self.assertEqual(resposta.status, 200)
        self.assertEqual(set(resposta.json), {"estado", "expira_em"})
        self.relogio.avancar(60)
        self.confere_erro(self.cliente.consultar("app:1"), 404, "nao-encontrada")
        self.cliente.concluir("app:1", self.reservar_nova())
        resposta = self.cliente.consultar("app:1")
        self.assertEqual(resposta.status, 200)
        self.assertEqual(set(resposta.json), {"estado", "expira_em"})
        self.assertEqual(resposta.json["estado"], "concluida")
        self.relogio.avancar(86400)
        self.confere_erro(self.cliente.consultar("app:1"), 404, "nao-encontrada")

    def test_13_vinte_reservas_simultaneas(self):
        largada = threading.Barrier(20)

        def reservar(_):
            largada.wait()
            return self.cliente.reservar("app:1").status

        with ThreadPoolExecutor(20) as linhas:
            status = sorted(linhas.map(reservar, range(20)))
        self.assertEqual(status, [201] + [409] * 19)

    def test_14_chave_invalida(self):
        for chave in ("a%20b", "a%2Fb", "%C3%A7", "a%0A", "a" * 201, ""):
            with self.subTest(chave=chave):
                self.confere_erro(self.cliente.reservar(chave), 400, "chave-invalida")
        self.reservar_nova("a" * 200)

    def test_15_prazos(self):
        invalidos = [
            {"reserva_segundos": 0.09}, {"reserva_segundos": 3601}, {"validade_segundos": 0.9},
            {"validade_segundos": 2592001}, {"reserva_segundos": "60"}, {"reserva_segundos": True},
            {"reserva_segundos": None}, {"desconhecido": 1}, [], b'{"reserva_segundos": NaN}',
        ]
        for corpo in invalidos:
            with self.subTest(corpo=corpo):
                self.confere_erro(self.cliente.reservar("app:1", corpo), 422, "prazo-invalido")
        self.reservar_nova("app:1", {"reserva_segundos": 0.5, "validade_segundos": 1.5})
        self.relogio.avancar(0.5)
        self.reservar_nova("app:1")
        self.relogio.avancar(59)
        self.assertEqual(self.cliente.reservar("app:1").status, 409)

    def test_17_chaves_nao_interferem(self):
        dono = self.reservar_nova("app:1")
        self.reservar_nova("app:2")
        self.cliente.concluir("app:1", dono)
        self.assertEqual(self.cliente.consultar("app:2").json["estado"], "em_andamento")

    def test_18_saude_com_contadores(self):
        dono = self.reservar_nova("app:1")
        self.cliente.reservar("app:1")
        self.cliente.concluir("app:1", dono)
        self.cliente.reservar("app:1")
        self.cliente.liberar("app:2", self.reservar_nova("app:2"))
        resposta = self.cliente.pedir("GET", "/saude")
        self.assertEqual(resposta.status, 200)
        self.assertEqual(resposta.json["bloco"], "idempotencia")
        self.assertEqual(resposta.json["versao"], "9.9.9")
        self.assertEqual(resposta.json["estado"], "ok")
        self.assertIs(resposta.json["pronto"], True)
        self.assertEqual(
            resposta.json["contadores"],
            {"reservas": 2, "repetidas": 2, "conclusoes": 1, "liberacoes": 1},
        )

    def test_18_19_armazenamento_ilegivel(self):
        self.arquivo.write_bytes(b"isto nao e um banco" * 500)
        saude = self.cliente.pedir("GET", "/saude")
        self.assertEqual((saude.status, saude.json["estado"]), (503, "indisponivel"))
        for resposta in (
            self.cliente.reservar("app:1"), self.cliente.consultar("app:1"),
            self.cliente.concluir("app:1", "x"), self.cliente.liberar("app:1", "x"),
        ):
            self.confere_erro(resposta, 503, "armazenamento-indisponivel")

    def test_18_arquivo_apagado_com_o_processo_de_pe(self):
        self.reservar_nova()
        self.arquivo.unlink()
        self.assertEqual(self.cliente.pedir("GET", "/saude").status, 503)
        self.confere_erro(self.cliente.reservar("app:1"), 503, "armazenamento-indisponivel")
        self.assertFalse(self.arquivo.exists(), "não pode recriar o arquivo vazio e esquecer as chaves em silêncio")

    def test_arquivo_travado_por_outro_processo(self):
        dono = self.reservar_nova()
        with closing(sqlite3.connect(self.arquivo, isolation_level=None)) as outro:
            outro.execute("BEGIN EXCLUSIVE")
            inicio = time.monotonic()
            resposta = self.cliente.reservar("app:1")
            self.assertLess(time.monotonic() - inicio, 4)
            self.confere_erro(resposta, 503, "armazenamento-indisponivel")
            outro.execute("ROLLBACK")
        self.assertEqual(self.cliente.concluir("app:1", dono).status, 204)

    def test_resposta_201_perdida_prende_a_chave_ate_a_reserva_vencer(self):
        self.cliente.enviar_cru(b"PUT /v1/chaves/app:1 HTTP/1.0\r\n\r\n").close()
        limite = time.monotonic() + 10
        while self.cliente.consultar("app:1").status != 200:
            self.assertLess(time.monotonic(), limite, "a reserva não foi gravada")
            time.sleep(0.01)
        resposta = self.cliente.reservar("app:1")
        self.assertEqual(resposta.status, 409)
        self.assertEqual(resposta.cabecalhos["Retry-After"], "60")
        self.assertNotIn("dono", resposta.json)
        self.relogio.avancar(60)
        self.reservar_nova()

    def test_18_volta_quando_o_armazenamento_volta(self):
        self.reservar_nova()
        guardado = self.arquivo.with_suffix(".guardado")
        self.arquivo.rename(guardado)
        self.assertEqual(self.cliente.reservar("app:1").status, 503)
        guardado.rename(self.arquivo)
        self.assertEqual(self.cliente.pedir("GET", "/saude").json["estado"], "ok")
        self.assertEqual(self.cliente.reservar("app:1").status, 409)

    def test_19_corpo_mais_curto_que_o_declarado(self):
        for corpo in (b"", b"{}"):
            with self.subTest(corpo=corpo):
                pedido = b"PUT /v1/chaves/app:1 HTTP/1.0\r\nContent-Length: 50\r\n\r\n" + corpo
                with self.cliente.enviar_cru(pedido) as conexao, http.client.HTTPResponse(conexao) as resposta:
                    resposta.begin()
                    self.confere_erro(
                        Resposta(resposta.status, resposta.headers, resposta.read()), 400, "corpo-malformado")
        self.assertEqual(self.cliente.consultar("app:1").status, 404)

    def test_19_corpo_malformado_rota_e_metodo_desconhecidos(self):
        for corpo in (b"{", b"\xff", b"[" * 4000):
            with self.subTest(corpo=corpo[:3]):
                self.confere_erro(self.cliente.reservar("app:1", corpo), 400, "corpo-malformado")
        self.confere_erro(self.cliente.reservar("app:1", b" " * 5000), 413, "corpo-malformado")
        self.confere_erro(self.cliente.pedir("GET", "/nada"), 404, "nao-encontrada")
        self.confere_erro(self.cliente.pedir("POST", "/v1/chaves/app:1"), 404, "nao-encontrada")
        self.confere_erro(self.cliente.pedir("PATCH", "/saude"), 501, "corpo-malformado")


if __name__ == "__main__":
    unittest.main()
