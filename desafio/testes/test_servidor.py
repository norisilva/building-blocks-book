"""O servidor do produto, por HTTP, com a função de decisão injetada."""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path

ESQUELETO = Path(__file__).resolve().parent.parent / "esqueleto"
if str(ESQUELETO) not in sys.path:
    sys.path.insert(0, str(ESQUELETO))

from produto.decisao import Decisao  # noqa: E402
from produto.servidor import LIMITE_DO_CORPO, Servidor  # noqa: E402

PRAZO = 30


def pedido(**mudancas):
    return {
        "identificador": "pedido-0001",
        "valor_centavos": 12500,
        "canal_origem": "canal-a",
        "contato": {"email": "pessoa@example.com", "telefone": None},
        **mudancas,
    }


def evento(data):
    return {
        "specversion": "1.0", "id": "evento-1", "source": "urn:exemplo:ingestao",
        "type": "exemplo.analise.solicitada.v1", "correlacao": "correlacao-1", "data": data,
    }


def sem(objeto, campo):
    return {chave: valor for chave, valor in objeto.items() if chave != campo}


def pedir(porta, metodo, caminho, corpo=None, cabecalhos=None):
    conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=PRAZO)
    try:
        conexao.request(metodo, caminho, corpo, cabecalhos or {})
        resposta = conexao.getresponse()
        return resposta.status, resposta.getheader("Content-Type"), json.loads(resposta.read())
    finally:
        conexao.close()


class TestServidor(unittest.TestCase):
    def setUp(self):
        self.recebidos = []
        self.registros = []
        self.resultado = Decisao(aceito=True, motivo="dentro do limite")
        self.servidor = Servidor(("127.0.0.1", 0), self.decidir, self.registrar)
        self.porta = self.servidor.server_address[1]
        linha = threading.Thread(target=self.servidor.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        linha.start()
        self.addCleanup(linha.join, PRAZO)
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)

    def decidir(self, recebido):
        self.recebidos.append(recebido)
        if isinstance(self.resultado, Exception):
            raise self.resultado
        return self.resultado

    def registrar(self, nivel, mensagem, **campos):
        self.registros.append({"nivel": nivel, "mensagem": mensagem, **campos})

    def enviar(self, corpo):
        return pedir(self.porta, "POST", "/v1/eventos", json.dumps(corpo),
                     {"Content-Type": "application/cloudevents+json"})

    def conferir_erro(self, resposta, status, codigo):
        self.assertEqual(resposta[:2], (status, "application/problem+json"))
        self.assertEqual(resposta[2].keys(), {"type", "title", "status", "detail"})
        self.assertEqual(resposta[2]["type"], f"urn:produto:erro:{codigo}")
        self.assertEqual(resposta[2]["status"], status)

    def test_pedido_aceito_devolve_o_pedido_com_a_decisao(self):
        status, tipo, corpo = self.enviar(evento(pedido()))
        self.assertEqual((status, tipo), (200, "application/json"))
        self.assertEqual(corpo, pedido(decisao="aceito", motivo="dentro do limite"))
        self.assertEqual(self.recebidos, [pedido()])

    def test_pedido_recusado(self):
        self.resultado = Decisao(aceito=False, motivo="valor zerado")
        status, _, corpo = self.enviar(evento(pedido(valor_centavos=0)))
        self.assertEqual(status, 200)
        self.assertEqual(corpo, pedido(valor_centavos=0, decisao="recusado", motivo="valor zerado"))

    def test_decidir_nao_consegue_mudar_o_pedido_devolvido(self):
        def altera(recebido):
            recebido["contato"]["email"] = None
            recebido["valor_centavos"] = 1
            return self.resultado
        self.servidor.decidir = altera
        self.assertEqual(self.enviar(evento(pedido()))[2], pedido(decisao="aceito", motivo="dentro do limite"))

    def test_evento_fora_do_esquema_responde_422_sem_chamar_decidir(self):
        casos = {
            "corpo que nao e objeto": [],
            "sem data": sem(evento(pedido()), "data"),
            "sem atributo do envelope": sem(evento(pedido()), "id"),
            "outra versao do envelope": {**evento(pedido()), "specversion": "0.3"},
            "data nulo": evento(None),
            "campo ausente": evento(sem(pedido(), "canal_origem")),
            "campo a mais": evento(pedido(outro=1)),
            "identificador vazio": evento(pedido(identificador="")),
            "canal numerico": evento(pedido(canal_origem=1)),
            "valor negativo": evento(pedido(valor_centavos=-1)),
            "valor em texto": evento(pedido(valor_centavos="100")),
            "valor booleano": evento(pedido(valor_centavos=True)),
            "valor fracionario": evento(pedido(valor_centavos=1.5)),
            "contato nulo": evento(pedido(contato=None)),
            "contato incompleto": evento(pedido(contato={"email": None})),
            "contato numerico": evento(pedido(contato={"email": None, "telefone": 1})),
        }
        for nome, corpo in casos.items():
            with self.subTest(nome):
                self.conferir_erro(self.enviar(corpo), 422, "evento-invalido")
        self.assertEqual(self.recebidos, [])

    def test_corpo_malformado_responde_400(self):
        for corpo in (b"{", b"\xff", b""):
            with self.subTest(corpo=corpo):
                self.conferir_erro(pedir(self.porta, "POST", "/v1/eventos", corpo), 400, "corpo-malformado")

    def test_corpo_acima_do_limite_responde_413(self):
        resposta = pedir(self.porta, "POST", "/v1/eventos", b" " * (LIMITE_DO_CORPO + 1))
        self.conferir_erro(resposta, 413, "corpo-grande")

    def test_tamanho_do_corpo_invalido_responde_400(self):
        resposta = pedir(self.porta, "POST", "/v1/eventos", None, {"Content-Length": "abc"})
        self.conferir_erro(resposta, 400, "corpo-malformado")

    def test_regra_nao_escrita_responde_500_com_o_texto_da_excecao(self):
        self.resultado = NotImplementedError("escreva decidir")
        resposta = self.enviar(evento(pedido()))
        self.conferir_erro(resposta, 500, "regra-nao-escrita")
        self.assertEqual(resposta[2]["detail"], "escreva decidir")

    def test_outra_excecao_responde_500_sem_repetir_o_conteudo(self):
        self.resultado = ValueError("pessoa@example.com")
        resposta = self.enviar(evento(pedido()))
        self.conferir_erro(resposta, 500, "falha-interna")
        self.assertNotIn("pessoa@example.com", json.dumps([resposta, self.registros]))
        self.assertEqual(self.registros[0]["evento_id"], "evento-1")
        self.assertEqual(self.registros[0]["correlacao"], "correlacao-1")
        self.assertEqual(self.registros[0]["erro"], "ValueError")

    def test_retorno_que_nao_e_decisao_valida_responde_500(self):
        for resultado in (None, True, {"aceito": True, "motivo": "x"}, Decisao("sim", "x"),
                          Decisao(True, ""), Decisao(True, None), Decisao(True, "x" * 201)):
            with self.subTest(resultado=resultado):
                self.resultado = resultado
                self.conferir_erro(self.enviar(evento(pedido())), 500, "decisao-invalida")

    def test_continua_atendendo_depois_de_falha(self):
        self.resultado = ValueError("x")
        self.enviar(evento(pedido()))
        self.resultado = Decisao(True, "x" * 200)
        self.assertEqual(self.enviar(evento(pedido()))[0], 200)

    def test_saude(self):
        status, tipo, corpo = pedir(self.porta, "GET", "/saude")
        self.assertEqual((status, tipo), (200, "application/json"))
        self.assertEqual(corpo, {"bloco": "produto", "versao": "1.0.0", "estado": "ok", "pronto": True,
                                 "dependencias": {}, "contadores": {}})

    def test_rota_inexistente_responde_404(self):
        for metodo, caminho in (("GET", "/v1/eventos"), ("POST", "/saude"), ("GET", "/")):
            with self.subTest(metodo=metodo, caminho=caminho):
                self.conferir_erro(pedir(self.porta, metodo, caminho), 404, "rota-inexistente")


class TestProcesso(unittest.TestCase):
    def iniciar(self, porta):
        processo = subprocess.Popen(
            [sys.executable, "-m", "produto"], cwd=ESQUELETO, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env={**os.environ, "PRODUTO_PORTA": str(porta), "PRODUTO_HOST": "127.0.0.1"},
        )
        # Encerra o processo se ele travar, para a leitura do stderr não esperar para sempre.
        vigia = threading.Timer(PRAZO, processo.kill)
        vigia.start()
        self.addCleanup(processo.stderr.close)
        self.addCleanup(processo.wait, PRAZO)
        self.addCleanup(processo.kill)
        self.addCleanup(vigia.cancel)
        return processo

    def test_anuncia_a_porta_e_atende(self):
        anuncio = json.loads(self.iniciar(0).stderr.readline())
        self.assertEqual(anuncio.keys(), {"quando", "nivel", "bloco", "mensagem", "host", "porta"})
        self.assertEqual((anuncio["bloco"], anuncio["mensagem"]), ("produto", "escutando"))
        self.assertEqual(pedir(anuncio["porta"], "GET", "/saude")[0], 200)

    def test_porta_ocupada_encerra_com_codigo_3(self):
        with socket.create_server(("127.0.0.1", 0)) as ocupada:
            processo = self.iniciar(ocupada.getsockname()[1])
            self.assertEqual(json.loads(processo.stderr.readline())["nivel"], "erro")
            self.assertEqual(processo.wait(PRAZO), 3)

    def test_porta_invalida_encerra_com_codigo_2(self):
        for porta in ("abc", "70000", ""):
            with self.subTest(porta=porta):
                processo = self.iniciar(porta)
                self.assertIn("PRODUTO_PORTA", json.loads(processo.stderr.readline())["mensagem"])
                self.assertEqual(processo.wait(PRAZO), 2)


if __name__ == "__main__":
    unittest.main()
