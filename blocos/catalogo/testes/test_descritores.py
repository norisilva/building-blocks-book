import json

from catalogo.descritores import ContratoIndisponivel, carregar
from testes.apoio import PASTA_DO_BLOCO, ComRaizes, descritor, gravar_bloco, gravar_json


class TesteBusca(ComRaizes):
    def nomes(self, texto="", forma=None):
        return [resumo["nome"] for resumo in carregar(self.raizes).buscar(texto, forma)]

    def setUp(self):
        super().setUp()
        self.gravar_cenario()

    def test_01_lista_em_ordem_de_nome_com_os_seis_campos(self):
        resumos = carregar(self.raizes).buscar()
        self.assertEqual([r["nome"] for r in resumos], ["aviso", "envio", "repeticao"])
        self.assertEqual(list(resumos[0]), ["nome", "titulo", "versao", "estado", "forma", "proposito"])

    def test_03_ignora_acento_e_maiuscula_e_casa_parte_de_palavra(self):
        for texto in ("reentrega", "IDEMPOTÊNCIA", "idempotencia", "duplic"):
            self.assertEqual(self.nomes(texto), ["repeticao"], texto)

    def test_04_ordena_por_termos_casados(self):
        self.assertEqual(self.nomes("enviar contábil"), ["envio", "aviso"])
        self.assertEqual(self.nomes("inexistente"), [])

    def test_05_termos_descartados_devolvem_todos(self):
        self.assertEqual(self.nomes("de para com a"), ["aviso", "envio", "repeticao"])
        self.assertEqual(self.nomes("para sms"), ["aviso"])


class TesteCarga(ComRaizes):
    def assertRecusado(self, trecho):
        catalogo = carregar(self.raizes)
        self.assertEqual(len(catalogo.recusados), 1, catalogo.recusados)
        self.assertIn(trecho, catalogo.recusados[0]["motivo"])
        return catalogo

    def test_08_contrato_fora_da_pasta(self):
        fora = [{"nome": "api", "tipo": "openapi", "caminho": "../segredo.json"}]
        gravar_bloco(self.raizes[0], "fora", contratos=fora)
        self.assertRecusado("fora da pasta")

    def test_09_nao_e_json(self):
        pasta = self.raizes[0] / "quebrado"
        pasta.mkdir()
        (pasta / "bloco.json").write_text("{", encoding="utf-8")
        self.assertRecusado("JSON")

    def test_09_valores_invalidos(self):
        contrato = {"nome": "api", "tipo": "openapi", "caminho": "contrato/openapi.json"}
        casos = {
            "forma": {"forma": "outra"},
            "estado": {"estado": "outro"},
            "tipo": {"contratos": [{**contrato, "tipo": "outro"}]},
            "repetido": {"contratos": [contrato, contrato]},
            "contratos": {"contratos": ["api"]},
            "texto": {"contratos": [{**contrato, "nome": ["api"]}]},
            "nome": {"nome": "diferente"},
        }
        for trecho, mudancas in casos.items():
            with self.subTest(trecho):
                gravar_json(self.raizes[0] / "bloco" / "bloco.json", {**descritor("bloco"), **mudancas})
                self.assertRecusado(trecho)

    def test_10_campos_obrigatorios_vem_do_esquema(self):
        esquema = json.loads((PASTA_DO_BLOCO / "contrato" / "bloco.schema.json").read_text(encoding="utf-8"))
        for campo in esquema["required"]:
            with self.subTest(campo):
                incompleto = descritor("bloco")
                del incompleto[campo]
                gravar_json(self.raizes[0] / "bloco" / "bloco.json", incompleto)
                self.assertRecusado(campo)

    def test_11_nome_repetido_recusa_o_segundo(self):
        gravar_bloco(self.raizes[0], "igual", titulo="Primeiro")
        gravar_bloco(self.raizes[1], "igual", titulo="Segundo")
        self.assertEqual(self.assertRecusado("repetido").descrever("igual")["titulo"], "Primeiro")

    def test_raiz_ilegivel_nao_derruba_as_outras(self):
        gravar_bloco(self.raizes[0], "bom")
        self.raizes[1].rmdir()
        self.assertEqual(len(self.assertRecusado("raiz").buscar()), 1)

    def test_c5_aceita_marca_de_ordem_de_bytes(self):
        gravar_bloco(self.raizes[0], "marcado", codificacao="utf-8-sig", titulo="Ação")
        self.assertEqual(carregar(self.raizes).descrever("marcado")["titulo"], "Ação")


class TesteContrato(ComRaizes):
    def test_07_dois_contratos_do_mesmo_tipo(self):
        pasta = gravar_bloco(self.raizes[0], "bloco", contratos=[
            {"nome": "api", "tipo": "openapi", "caminho": "contrato/openapi.json"},
            {"nome": "destino", "tipo": "openapi", "caminho": "contrato/destino.json"},
            {"nome": "ausente", "tipo": "openapi", "caminho": "contrato/ausente.json"}])
        gravar_json(pasta / "contrato" / "destino.json", {"qual": "destino"})
        catalogo = carregar(self.raizes)
        self.assertEqual(catalogo.contrato("bloco", "destino"), {"qual": "destino"})
        self.assertIn("openapi", catalogo.contrato("bloco", "api"))
        for nome in ("ausente", "outro"):
            with self.assertRaises(ContratoIndisponivel):
                catalogo.contrato("bloco", nome)
