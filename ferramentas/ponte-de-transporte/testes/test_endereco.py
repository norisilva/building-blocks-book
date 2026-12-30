"""A ponte só fala com o emulador. Nada aqui precisa dele nem do boto3."""
import json
import unittest

from ponte_de_transporte.emulador import EnderecoRecusado, conferir_endereco
from testes.processo import SEM_EMULADOR, Processo, conectar_com_ambiente, evento, executar, precisa_do_boto3

EXTERNOS = ("https://sqs.us-east-1.amazonaws.com", "http://10.0.0.1:4566", "http://localhost.example.com:4566",
            "http://localhost@example.com", "http://example.com#localhost", "http://localhost:4566/outro",
            "http://localhost\n.example.com", "http://127.0.0.2:4566", "http://localhost:99999", "localhost:4566", "")


class Endereco(unittest.TestCase):
    def test_aceita_so_a_propria_maquina(self):
        for endereco in ("http://localhost:4566", "http://127.0.0.1:4566", "http://[::1]:4566", "http://localhost"):
            with self.subTest(endereco):
                self.assertEqual(conferir_endereco(endereco), endereco)

    def test_recusa_endereco_externo(self):
        for endereco in EXTERNOS:
            with self.subTest(endereco), self.assertRaises(EnderecoRecusado):
                conferir_endereco(endereco)

    def test_processo_encerra_com_codigo_2_e_log_json(self):
        saida = executar(PONTE_ENDPOINT="https://sqs.us-east-1.amazonaws.com")
        self.assertEqual(saida.returncode, 2)
        linha = json.loads(saida.stderr)
        self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(linha))
        self.assertIn("PONTE_ENDPOINT", linha["mensagem"])

    def test_configuracao_invalida_encerra_com_codigo_2(self):
        for trocas in ({"PONTE_PORTA": "abc"}, {"PONTE_PREFIXO": "com.ponto"}):
            with self.subTest(trocas):
                self.assertEqual(executar(**trocas).returncode, 2)


@precisa_do_boto3
class Cliente(unittest.TestCase):
    def test_pedido_para_outro_host_e_barrado_antes_do_envio(self):
        from ponte_de_transporte.emulador import barrar_externo

        class Pedido:
            url = "https://sqs.us-east-1.amazonaws.com/"
        with self.assertRaises(EnderecoRecusado):
            barrar_externo(Pedido)

    def test_credencial_do_ambiente_nao_e_usada(self):
        sns, sqs = conectar_com_ambiente(AWS_ACCESS_KEY_ID="do-ambiente", AWS_PROFILE="perfil-que-nao-existe")
        for cliente in (sns, sqs):
            self.assertEqual(cliente._request_signer._credentials.access_key, "teste")


@precisa_do_boto3
class SemEmulador(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ponte = Processo(PONTE_ENDPOINT=SEM_EMULADOR)
        cls.addClassCleanup(cls.ponte.encerrar)

    def test_c1_c2_saude_indisponivel_e_nao_pronta(self):
        status, corpo = self.ponte.pedir("GET", "/saude")
        self.assertEqual((status, corpo["estado"], corpo["pronto"]), (503, "indisponivel", False))
        self.assertEqual(corpo["bloco"], "ponte-de-transporte")

    def test_operacao_responde_500_do_contrato(self):
        status, corpo = self.ponte.pedir("POST", "/v1/topicos/t/assinaturas/a/leituras", {})
        self.assertEqual((status, corpo["type"]), (500, "urn:ferramenta:transporte-local:erro:falha-interna"))

    def test_c4_todo_log_e_json_com_os_campos_comuns(self):
        self.ponte.pedir("POST", "/v1/topicos/t/mensagens", evento())
        linhas = [json.loads(linha) for linha in list(self.ponte.linhas)]
        self.assertTrue(all({"quando", "nivel", "bloco", "mensagem"} <= set(linha) for linha in linhas))

    def test_c3_porta_ocupada_encerra_com_codigo_3(self):
        self.assertEqual(executar(PONTE_PORTA=str(self.ponte.porta)).returncode, 3)

    def test_validacoes_nao_dependem_do_emulador(self):
        casos = (("POST", "/v1/topicos/t/mensagens", b"{", 400, "corpo-malformado"),
                 ("POST", "/v1/topicos/t/mensagens", {"id": "x"}, 400, "evento-invalido"),
                 ("PUT", "/v1/topicos/T/assinaturas/a", {}, 400, "nome-invalido"),
                 ("PUT", "/v1/topicos/t/assinaturas/a", {"max_entregas": 0}, 422, "parametro-invalido"),
                 ("POST", "/v1/topicos/t/mensagens", b" " * (255 * 1024 + 1), 413, "corpo-grande"),
                 ("GET", "/outra", None, 404, "nao-encontrado"))
        for metodo, caminho, corpo, status, codigo in casos:
            with self.subTest(codigo):
                obtido, problema = self.ponte.pedir(metodo, caminho, corpo)
                self.assertEqual((obtido, problema["type"].rsplit(":", 1)[1]), (status, codigo))
