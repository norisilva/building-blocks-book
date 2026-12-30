"""O que a ESPEC promete em "Como falha", e a identidade do próprio bloco."""

import contextlib
import http.client
import io
import json
import socket
import threading

from catalogo.bloco import PASTA_DE_CONTRATOS, ler_json
from catalogo.descritores import Regras
from catalogo.rotas import Servidor
from testes.apoio import PASTA_DO_BLOCO, PRAZO, ComRaizes, gravar_bloco, gravar_json

PROBLEMA = "application/problem+json"
SUBSTITUTO_SOLTO = '"\\ud800"'  # JSON válido que não existe em UTF-8
NUMEROS_FORA_DO_JSON = ("NaN", "Infinity", "-Infinity", "1e999")


def ler_json_estrito(texto):
    def recusar(constante):
        raise AssertionError(f"{constante} não é JSON")
    return json.loads(texto, parse_constant=recusar)


class CatalogoComDefeito:
    recusados = []

    def descrever(self, _nome):
        raise RuntimeError("detalhe interno")


class TesteFalhas(ComRaizes):
    def pedir(self, processo, metodo, caminho):
        conexao = http.client.HTTPConnection("127.0.0.1", processo.anuncio["porta"], timeout=PRAZO)
        self.addCleanup(conexao.close)
        conexao.request(metodo, caminho)
        resposta = conexao.getresponse()
        return resposta, resposta.read()

    def test_metodo_diferente_de_get_responde_405_em_problem_json(self):
        gravar_bloco(self.raizes[0], "bom")
        processo = self.iniciar()
        for metodo in ("POST", "PUT", "DELETE"):
            resposta, corpo = self.pedir(processo, metodo, "/v1/blocos")
            self.assertEqual((resposta.status, resposta.headers["Content-Type"]), (405, PROBLEMA), metodo)
            self.assertEqual(resposta.headers["Allow"], "GET")
            self.assertEqual(json.loads(corpo)["type"], "urn:bloco:catalogo:erro:metodo-nao-aceito")
        resposta, corpo = self.pedir(processo, "HEAD", "/v1/blocos")
        self.assertEqual((resposta.status, corpo), (405, b""))

    def test_pedido_que_a_biblioteca_recusa_responde_problem_json(self):
        resposta, corpo = self.pedir(self.iniciar(), "GET", "/" + "a" * 70_000)
        self.assertEqual((resposta.status, resposta.headers["Content-Type"]), (414, PROBLEMA))
        self.assertEqual(json.loads(corpo)["status"], 414)

    def test_texto_sem_utf8_recusa_so_aquele_descritor(self):
        gravar_bloco(self.raizes[0], "bom")
        pasta = gravar_bloco(self.raizes[0], "ruim", titulo="TROCAR")
        arquivo = pasta / "bloco.json"
        arquivo.write_text(arquivo.read_text(encoding="utf-8").replace('"TROCAR"', SUBSTITUTO_SOLTO), encoding="utf-8")
        processo = self.iniciar()
        self.assertEqual([bloco["nome"] for bloco in processo.obter("/v1/blocos")[2]["blocos"]], ["bom"])
        self.assertEqual(processo.obter("/saude")[2]["estado"], "degradado")

    def test_09_numero_fora_do_json_recusa_so_aquele_descritor(self):
        gravar_bloco(self.raizes[0], "bom")
        for posicao, numero in enumerate(NUMEROS_FORA_DO_JSON):
            arquivo = gravar_bloco(self.raizes[0], f"ruim{posicao}", versao="TROCAR") / "bloco.json"
            arquivo.write_text(arquivo.read_text(encoding="utf-8").replace('"TROCAR"', numero), encoding="utf-8")
        processo = self.iniciar()
        corpo = ler_json_estrito(self.pedir(processo, "GET", "/v1/blocos")[1])
        self.assertEqual([bloco["nome"] for bloco in corpo["blocos"]], ["bom"])
        saude = processo.obter("/saude")[2]
        self.assertEqual((saude["estado"], len(saude["recusados"])), ("degradado", len(NUMEROS_FORA_DO_JSON)))

    def test_contrato_com_numero_fora_do_json_responde_404(self):
        contratos = [{"nome": f"c{posicao}", "tipo": "openapi", "caminho": f"contrato/c{posicao}.json"}
                     for posicao in range(len(NUMEROS_FORA_DO_JSON))]
        pasta = gravar_bloco(self.raizes[0], "bloco", contratos=contratos)
        for contrato, numero in zip(contratos, NUMEROS_FORA_DO_JSON):
            (pasta / contrato["caminho"]).write_text(f'{{"valor": {numero}}}', encoding="utf-8")
        processo = self.iniciar()
        for contrato, numero in zip(contratos, NUMEROS_FORA_DO_JSON):
            resposta = processo.obter(f"/v1/blocos/bloco/contratos/{contrato['nome']}")
            self.assertEqual(resposta[:2], (404, PROBLEMA), numero)

    def test_mcp_nao_devolve_numero_fora_do_json(self):
        linhas = [f'{{"jsonrpc": "2.0", "id": {numero}, "method": "ping"}}'.encode()
                  for numero in NUMEROS_FORA_DO_JSON]
        saida, codigo = self.iniciar("mcp").trocar(*linhas)
        respostas = [ler_json_estrito(linha) for linha in saida.splitlines()]
        self.assertEqual(codigo, 0)
        self.assertEqual([resposta["error"]["code"] for resposta in respostas], [-32700] * len(linhas))

    def test_endereco_malformado_responde_400(self):
        processo = self.iniciar()
        with socket.create_connection(("127.0.0.1", processo.anuncio["porta"]), timeout=PRAZO) as conexao:
            conexao.sendall(b"GET http://[ HTTP/1.1\r\nHost: x\r\n\r\n")
            resposta = http.client.HTTPResponse(conexao)
            resposta.begin()
            self.assertEqual((resposta.status, resposta.headers["Content-Type"]), (400, PROBLEMA))

    def test_falha_interna_responde_500_sem_expor_o_detalhe(self):
        log = io.StringIO()
        with contextlib.redirect_stderr(log), Servidor(("127.0.0.1", 0), CatalogoComDefeito()) as servidor:
            linha = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.05})
            linha.start()
            try:
                conexao = http.client.HTTPConnection("127.0.0.1", servidor.server_port, timeout=PRAZO)
                conexao.request("GET", "/v1/blocos/qualquer")
                resposta = conexao.getresponse()
                corpo = resposta.read()
                conexao.close()
            finally:
                servidor.shutdown()
                linha.join(PRAZO)
        self.assertEqual((resposta.status, resposta.headers["Content-Type"]), (500, PROBLEMA))
        self.assertNotIn(b"detalhe interno", corpo)
        self.assertEqual(json.loads(log.getvalue())["erro"], "RuntimeError")

    def test_forma_vazia_responde_422(self):
        self.assertEqual(self.iniciar().obter("/v1/blocos?forma=")[:2], (422, PROBLEMA))

    def test_interface_vazia_usa_a_padrao(self):
        self.assertEqual(self.iniciar(CATALOGO_HOST="").anuncio["host"], "127.0.0.1")

    def test_linha_de_log_termina_so_com_quebra_simples(self):
        processo = self.iniciar()
        self.assertTrue(processo.anuncio)
        self.assertFalse(processo.linhas_de_log[0].endswith(b"\r\n"))

    def test_contrato_ilegivel_falha_sozinho(self):
        pasta = gravar_bloco(self.raizes[0], "bloco", contratos=[
            {"nome": nome, "tipo": "openapi", "caminho": f"contrato/{nome}.json"}
            for nome in ("bom", "ausente", "quebrado")])
        gravar_json(pasta / "contrato" / "bom.json", {"openapi": "3.1.0"})
        (pasta / "contrato" / "quebrado.json").write_text("{", encoding="utf-8")
        processo = self.iniciar()
        for nome in ("ausente", "quebrado"):
            self.assertEqual(processo.obter(f"/v1/blocos/bloco/contratos/{nome}")[:2], (404, PROBLEMA), nome)
        self.assertEqual(processo.obter("/v1/blocos/bloco/contratos/bom")[0], 200)

    def test_nenhuma_raiz_legivel_sobe_indisponivel(self):
        processo = self.iniciar(CATALOGO_RAIZES=str(self.raizes[0] / "inexistente"))
        status, _, saude = processo.obter("/saude")
        self.assertEqual((status, saude["estado"], saude["pronto"]), (503, "indisponivel", True))
        self.assertEqual(saude["recusados"][0]["motivo"], "raiz ilegível")
        self.assertEqual(processo.obter("/v1/blocos")[::2], (200, {"blocos": []}))


class TesteIdentidade(ComRaizes):
    def test_descritor_do_catalogo_passa_nas_proprias_regras(self):
        proprio = ler_json(PASTA_DO_BLOCO / "bloco.json")
        Regras(ler_json(PASTA_DE_CONTRATOS / "bloco.schema.json")).conferir(proprio, PASTA_DO_BLOCO)
        for contrato in proprio["contratos"]:
            self.assertTrue((PASTA_DO_BLOCO / contrato["caminho"]).is_file(), contrato["caminho"])

    def test_c2_saude_traz_a_versao_do_descritor(self):
        versao = ler_json(PASTA_DO_BLOCO / "bloco.json")["versao"]
        self.assertEqual(self.iniciar().obter("/saude")[2]["versao"], versao)

    def test_exemplo_de_mcp_e_atendido(self):
        gravar_bloco(self.raizes[0], "bom", palavras_chave=["duplicidade"])
        linhas = (PASTA_DO_BLOCO / "exemplos" / "consulta-mcp.jsonl").read_bytes().splitlines()
        saida, codigo = self.iniciar("mcp").trocar(*linhas)
        respostas = [json.loads(linha) for linha in saida.splitlines()]
        self.assertEqual((codigo, len(respostas)), (0, len(linhas)))
        self.assertEqual(respostas[-1]["result"]["structuredContent"]["blocos"][0]["nome"], "bom")
