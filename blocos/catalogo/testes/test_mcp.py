import json

from testes.apoio import PASTA_DO_BLOCO, ComRaizes, gravar_bloco

ATUAL, LEGADA = "2026-07-28", "2025-11-25"
PREFIXO = "io.modelcontextprotocol/"


def meta(versao=ATUAL):
    return {PREFIXO + "protocolVersion": versao, PREFIXO + "clientCapabilities": {}}


def pedido(metodo, id=1, _meta=None, **params):
    return {"jsonrpc": "2.0", "id": id, "method": metodo, "params": {**params, "_meta": _meta or meta()}}


def chamada(ferramenta, id=1, **argumentos):
    return pedido("tools/call", id, name=ferramenta, arguments=argumentos)


def sem_meta(metodo, id=1, **params):
    return {"jsonrpc": "2.0", "id": id, "method": metodo, "params": params}


class TesteMcp(ComRaizes):
    def setUp(self):
        super().setUp()
        self.gravar_cenario()

    def conversar(self, *linhas):
        saida, codigo = self.iniciar("mcp").trocar(*linhas)
        self.assertEqual(codigo, 0)
        self.assertNotIn(b"\r", saida)
        self.assertTrue(saida == b"" or saida.endswith(b"\n"))
        return [json.loads(linha) for linha in saida.decode("utf-8").splitlines()]

    def assertErro(self, resposta, codigo):
        self.assertEqual(resposta["error"]["code"], codigo)

    def test_13_discover(self):
        resultado = self.conversar(pedido("server/discover"))[0]["result"]
        self.assertEqual(resultado["resultType"], "complete")
        self.assertEqual(resultado["supportedVersions"], [ATUAL, LEGADA])
        self.assertIn("tools", resultado["capabilities"])
        self.assertTrue(resultado["instructions"])
        self.assertGreaterEqual(resultado["ttlMs"], 0)
        self.assertEqual(resultado["cacheScope"], "public")
        self.assertEqual(resultado["_meta"][PREFIXO + "serverInfo"]["name"], "catalogo")

    def test_14_tools_list_igual_ao_contrato(self):
        contrato = json.loads((PASTA_DO_BLOCO / "contrato" / "mcp.json").read_text(encoding="utf-8"))
        respostas = self.conversar(pedido("tools/list"), pedido("tools/list", 2))
        for resposta in respostas:
            self.assertEqual(resposta["result"]["tools"], contrato["tools"])
            self.assertEqual(resposta["result"]["cacheScope"], "public")

    def test_15_buscar_igual_ao_http(self):
        resultado = self.conversar(chamada("buscar_blocos", texto="enviar"))[0]["result"]
        self.assertEqual(resultado["structuredContent"], self.iniciar().obter("/v1/blocos?busca=enviar")[2])
        self.assertEqual(json.loads(resultado["content"][0]["text"]), resultado["structuredContent"])

    def test_16_17_18_ferramentas(self):
        respostas = self.conversar(
            chamada("descrever_bloco", nome="repeticao"),
            chamada("obter_contrato", nome="repeticao", contrato="api"),
            chamada("descrever_bloco", nome="nada"),
            chamada("obter_contrato", nome="repeticao", contrato="nada"),
            chamada("descrever_bloco"),
            chamada("buscar_blocos", forma="outra"),
            chamada("inexistente"))
        resultados = [resposta.get("result") for resposta in respostas]
        self.assertEqual(resultados[0]["structuredContent"]["titulo"], "Idempotência")
        self.assertEqual(resultados[1]["structuredContent"]["openapi"], "3.1.0")
        for resultado, trecho in zip(resultados[2:6], ("buscar_blocos", "api", "nome", "forma")):
            self.assertTrue(resultado["isError"])
            self.assertIn(trecho, resultado["content"][0]["text"])
        self.assertErro(respostas[6], -32602)

    def test_19_24_28_cada_pedido_precisa_de_meta(self):
        so_versao = {PREFIXO + "protocolVersion": ATUAL}
        so_capacidades = {PREFIXO + "clientCapabilities": {}}
        respostas = self.conversar(
            pedido("tools/list"), sem_meta("tools/list", 2),
            pedido("tools/list", 3, so_versao), pedido("tools/list", 4, so_capacidades))
        self.assertIn("result", respostas[0])
        for resposta in respostas[1:]:
            self.assertErro(resposta, -32602)

    def test_20_versao_nao_atendida(self):
        antiga, legada = self.conversar(
            pedido("tools/list", _meta=meta("1900-01-01")), pedido("tools/list", _meta=meta(LEGADA)))
        self.assertErro(antiga, -32022)
        self.assertEqual(antiga["error"]["data"], {"supported": [ATUAL, LEGADA], "requested": "1900-01-01"})
        self.assertEqual(legada["result"]["resultType"], "complete")

    def test_21_metodo_inexistente_e_linha_invalida(self):
        respostas = self.conversar(pedido("nada"), b"{quebrado", b"\xff", b"[]", pedido("tools/list", 2))
        self.assertErro(respostas[0], -32601)
        for resposta in respostas[1:3]:
            self.assertErro(resposta, -32700)
            self.assertNotIn("id", resposta)
        self.assertErro(respostas[3], -32600)
        self.assertEqual(respostas[4]["id"], 2)

    def test_22_25_notificacao_sem_resposta(self):
        notificacao = {"jsonrpc": "2.0", "method": "tools/list"}
        self.assertEqual(self.conversar(notificacao, {**notificacao, "method": "nada"}), [])

    def test_23_descritor_recusado_nao_suja_o_stdout(self):
        gravar_bloco(self.raizes[0], "ruim", forma="outra")
        self.assertEqual(len(self.conversar(pedido("tools/list"), chamada("buscar_blocos", 2))), 2)

    def test_26_27_compatibilidade(self):
        respostas = self.conversar(
            sem_meta("initialize", protocolVersion=LEGADA, capabilities={}, clientInfo={}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            sem_meta("tools/list", 2), sem_meta("tools/call", 3, name="buscar_blocos"), sem_meta("ping", 4),
            sem_meta("initialize", 5, protocolVersion="2024-01-01"))
        self.assertEqual([resposta["id"] for resposta in respostas], [1, 2, 3, 4, 5])
        abertura, lista, busca, eco, outra = (resposta["result"] for resposta in respostas)
        for resultado in (abertura, outra):
            self.assertEqual(resultado["protocolVersion"], LEGADA)
            self.assertIn("tools", resultado["capabilities"])
            self.assertEqual(resultado["serverInfo"]["name"], "catalogo")
        self.assertEqual(len(lista["tools"]), 3)
        self.assertEqual(len(busca["structuredContent"]["blocos"]), 3)
        self.assertEqual(eco, {})
