import json
import tempfile
import unittest
from pathlib import Path

from comunicacao.configuracao import ErroConfiguracao, carregar
from comunicacao.modelos import ErroPreenchimento, carregar_modelos
from comunicacao.pedido import identificador, montar_pedidos
from comunicacao.regras import escolher_regra
from testes.apoio import evento, gravar_modelo, montar_pasta


EXEMPLOS = Path(__file__).resolve().parents[1] / "exemplos"


class ComPasta(unittest.TestCase):
    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        self.pasta = temporaria.name

    def carregar(self, **mudancas):
        config = carregar(montar_pasta(self.pasta, **mudancas), {})
        return config, carregar_modelos(config)

    def modelo(self, textos, **opcoes):
        """Troca o modelo da única regra e devolve o que foi carregado."""
        gravar_modelo(self.pasta, "teste", textos, **opcoes)
        regra = {"modelo": "teste", "canais": list(textos)}
        return self.carregar(regras=[regra])[1]["teste"]


class TesteModelos(ComPasta):
    def preencher(self, texto, dados, limite=160):
        modelo = self.modelo({"sms": texto})
        return modelo.preencher("sms", evento(data=dados), limite)["corpo"]

    def test_01_07_substitui_campos_e_preserva_o_resto(self):
        self.assertEqual(self.preencher("{{$.a.b}} {{ @.subject }} {{$.n}} {{$.f}}",
                                        {"a": {"b": "x"}, "n": 7, "f": 1.5}), "x pedido-0001 7 1.5")
        self.assertEqual(self.preencher("sem campo {{ aberta", {}), "sem campo {{ aberta")
        self.assertEqual(self.preencher("{{$.a}}", {"a": "{{$.b}}"}), "{{$.b}}")

    def test_02_03_campo_ausente_ou_de_tipo_errado(self):
        for dados in ({}, {"campo": None}, {"campo": True}, {"campo": ["segredo"]}, {"campo": {"x": "segredo"}}):
            with self.subTest(dados), self.assertRaises(ErroPreenchimento) as erro:
                self.preencher("{{$.campo}}", dados)
            for parte in ("teste", "sms", "$.campo"):
                self.assertIn(parte, str(erro.exception))
            self.assertNotIn("segredo", str(erro.exception))

    def test_04_assunto_do_email(self):
        modelo = self.modelo({"email": "Assunto: Oi {{$.n}}\n\nCorpo\n\nfim\n"})
        self.assertEqual(modelo.preencher("email", evento(data={"n": 1}), 160),
                         {"assunto": "Oi 1", "corpo": "Corpo\n\nfim"})
        with self.assertRaises(ErroConfiguracao):
            self.modelo({"email": "Corpo sem assunto\n"})
        for quebra in ("\n", "\r"):
            with self.subTest(quebra), self.assertRaisesRegex(ErroPreenchimento, "assunto"):
                modelo.preencher("email", evento(data={"n": f"x{quebra}Bcc: y"}), 160)

    def test_05_limite_de_sms(self):
        self.assertEqual(self.preencher("12\n45\n\n", {}, limite=5), "12\n45")
        with self.assertRaises(ErroPreenchimento):
            self.preencher("123456", {}, limite=5)

    def test_06_quebra_de_linha_e_acento(self):
        self.assertEqual(self.preencher("ação\r\ncoração\r\n", {}), "ação\ncoração")

    def test_07_marcador_que_nao_e_caminho(self):
        with self.assertRaisesRegex(ErroConfiguracao, "nome"):
            self.modelo({"sms": "{{nome}}"})

    def test_22_modelo_incompleto(self):
        with self.assertRaisesRegex(ErroConfiguracao, "inexistente"):
            self.carregar(regras=[{"modelo": "inexistente", "canais": ["sms"]}])
        with self.assertRaisesRegex(ErroConfiguracao, "email.txt"):
            self.modelo({"sms": "x"}, canais=["sms", "email"])
        with self.assertRaisesRegex(ErroConfiguracao, "sms"):
            self.carregar(regras=[{"modelo": "analise-aceita", "canais": ["sms"]}])

    def test_22_pasta_sem_modelo_json(self):
        Path(self.pasta, "modelos", "vazio").mkdir(parents=True)
        with self.assertRaisesRegex(ErroConfiguracao, "vazio.*modelo.json"):
            self.carregar(regras=[{"modelo": "vazio", "canais": ["sms"]}])


class TesteRegras(unittest.TestCase):
    def test_08_primeira_que_casa(self):
        regras = [{"quando": {"caminho": "$.n", "igual": 1}, "modelo": "a"}, {"modelo": "b"}]
        for dados, esperado in (({"n": 1}, "a"), ({"n": "1"}, "b"), ({"n": True}, "b"), ({}, "b")):
            with self.subTest(dados):
                self.assertEqual(escolher_regra(regras, evento(data=dados))["modelo"], esperado)
        self.assertIsNone(escolher_regra(regras[:1], evento(data={})))


class TestePedido(ComPasta):
    def pedidos(self, origem):
        config, modelos = self.carregar()
        return montar_pedidos(config, modelos, config["regras"][0], origem)

    def test_10_13_15_um_evento_por_canal_com_os_atributos(self):
        sms, email = self.pedidos(evento())
        self.assertEqual(sms["data"], {
            "canal": "sms", "destinatario": "+000000001", "corpo": "Análise pedido-0001 não aprovada.",
            "modelo": "analise-recusada", "versao_modelo": "1.2.0"})
        self.assertEqual(email["data"]["destinatario"], "pessoa@example.com")
        self.assertEqual(email["data"]["assunto"], "Análise pedido-0001")
        self.assertEqual(sms["source"], "urn:bloco:comunicacao:comunicacao-exemplo")
        self.assertEqual(sms["type"], "exemplo.comunicacao.solicitada.v1")
        self.assertEqual((sms["origemtopico"], sms["origemid"]), ("analises.decididas", evento()["id"]))
        self.assertEqual((sms["subject"], sms["correlacao"], sms["duplicidadeverificada"]),
                         ("pedido-0001", "c-1", False))
        self.assertRegex(sms["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertRegex(sms["traceparent"], "^00-0af7651916cd43dd8448eb211c80319c-[0-9a-f]{16}-01$")
        self.assertNotEqual(sms["traceparent"], evento()["traceparent"])
        self.assertFalse({"recebidoem", "entregas"} & sms.keys())

    def test_14_id_deterministico(self):
        origem = evento()
        self.assertEqual(identificador("comunicacao", origem["source"], origem["id"], "analise-aceita", "email"),
                         "ca886d16-9343-5ef9-a6d4-220f7e8a8a95")
        ids = [[pedido["id"] for pedido in self.pedidos(origem)] for _ in range(2)]
        self.assertEqual(ids[0], ids[1])
        self.assertNotEqual(ids[0][0], ids[0][1])

    def test_15_origem_sem_rastreio(self):
        origem = evento(source="urn:sistema:canal-a", id="a-778", traceparent="00-" + "0" * 32 + "-" + "1" * 16 + "-01")
        for atributo in ("correlacao", "subject", "duplicidadeverificada"):
            del origem[atributo]
        pedido = self.pedidos(origem)[0]
        self.assertEqual(pedido["correlacao"], "e88328ac-f55f-5a3e-a649-69c9c54f9c3c")
        self.assertRegex(pedido["traceparent"], "^00-(?!0{32})[0-9a-f]{32}-[0-9a-f]{16}-01$")
        self.assertFalse({"subject", "duplicidadeverificada"} & pedido.keys())

    def test_15_correlacao_que_nao_e_texto_e_trocada_pela_derivada(self):
        origem = evento(correlacao={"a": 1})
        esperada = identificador("correlacao", origem["source"], origem["id"])
        self.assertEqual(self.pedidos(origem)[0]["correlacao"], esperada)

    def test_11_12_canal_sem_destinatario_e_pulado(self):
        dados = evento()["data"]
        for telefone in ({}, {"telefone": None}, {"telefone": ""}):
            origem = evento(data={**dados, "contato": {"email": "a@example.com", **telefone}})
            self.assertEqual([p["data"]["canal"] for p in self.pedidos(origem)], ["email"])
        self.assertEqual(self.pedidos(evento(data={**dados, "contato": {}})), [])
        with self.assertRaises(ErroPreenchimento):
            self.pedidos(evento(data={**dados, "contato": {"telefone": ["x"]}}))


class TesteConfiguracao(ComPasta):
    def test_padroes_precedencia_e_24_pasta_relativa(self):
        caminho = montar_pasta(self.pasta, transporte=None, leitura=None, pausa=None)
        config = carregar(caminho, {})
        self.assertEqual(config["transporte"], {
            "url": "http://127.0.0.1:8090", "max_entregas": 5, "visibilidade_segundos": 30})
        self.assertEqual(config["saida"]["sem_assinante"], "recusar")
        self.assertEqual(config["limites"]["sms_caracteres"], 160)
        self.assertEqual(config["leitura"], {"max": 10, "espera_segundos": 5})
        self.assertEqual(config["pausa"], {"inicial_segundos": 2, "maxima_segundos": 60})
        self.assertEqual(config["modelos_dir"], str(caminho.parent.resolve() / "modelos"))
        self.assertEqual(carregar(caminho, {"TRANSPORTE_URL": "http://x"})["transporte"]["url"], "http://x")

    def test_23_configuracao_invalida_cita_o_campo(self):
        casos = {
            "regras": {"regras": [{"modelo": "analise-recusada", "canais": ["fax"]}]},
            "destinatarios": {"destinatarios": {"email": "$.contato.email"}},
            "extra": {"extra": 1},
            "saida.topico": {"saida": {"topico": "analises.decididas", "tipo": "exemplo.a.v1"}},
            "assinatura": {"assinatura": None},
            "pausa.inicial_segundos": {"pausa": {"inicial_segundos": 3601, "maxima_segundos": 3601}},
            "pausa.maxima_segundos": {"pausa": {"maxima_segundos": float("inf")}},
        }
        for campo, mudanca in casos.items():
            with self.subTest(campo), self.assertRaisesRegex(ErroConfiguracao, campo):
                self.carregar(**mudanca)


    def test_23_endereco_do_transporte_invalido(self):
        caminho = montar_pasta(self.pasta)
        for url in ("x", "http://", "http://[", "http://x:abc", "http://x:70000", "http://a b", "http://x/é",
                    "http://:80", "http://u:s@x", "http://x\n"):
            with self.subTest(url), self.assertRaisesRegex(ErroConfiguracao, "transporte.url"):
                carregar(caminho, {"TRANSPORTE_URL": url})
        for url in ("http://x:80", "https://x/base", "http://[::1]:80"):
            self.assertEqual(carregar(caminho, {"TRANSPORTE_URL": url})["transporte"]["url"], url)


class TesteExemplos(unittest.TestCase):
    def test_cada_evento_de_exemplo_preenche_os_canais_da_regra(self):
        config = carregar(EXEMPLOS / "configuracao.json", {})
        modelos = carregar_modelos(config)
        for arquivo, canais in (("evento-recusado.json", ["sms", "email"]), ("evento-aceito.json", ["email"])):
            with self.subTest(arquivo):
                origem = json.loads((EXEMPLOS / arquivo).read_text(encoding="utf-8-sig"))
                regra = escolher_regra(config["regras"], origem)
                pedidos = montar_pedidos(config, modelos, regra, origem)
                self.assertEqual([pedido["data"]["canal"] for pedido in pedidos], canais)
