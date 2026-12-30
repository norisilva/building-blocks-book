import json

from testes.apoio import ESQUEMA, EXCECAO, CasoComRepositorio


class Descritor(CasoComRepositorio):
    def test_03_descritor_malformado_gera_so_r02(self):
        for texto in ("{ quebrado", "[]", "null"):
            with self.subTest(texto=texto):
                self.gravar(self.bloco / "bloco.json", texto)
                self.exigir("R02", "bloco.json")

    def test_03_campos_de_tipo_errado_nao_quebram_a_execucao(self):
        for campo in list(self.descritor):
            for valor in (None, 7, "x", [1], {"a": 1}):
                with self.subTest(campo=campo, valor=valor):
                    self.gravar_json(self.bloco / "bloco.json", {**self.descritor, campo: valor})
                    self.assertEqual("", self.rodar().stderr)

    def test_04_valor_fora_da_lista_gera_r02(self):
        for campo in ("forma", "estado"):
            with self.subTest(campo=campo):
                self.gravar_json(self.bloco / "bloco.json", {**self.descritor, campo: "outra"})
                self.exigir("R02", campo)

    def test_04_tipo_de_contrato_fora_da_lista_gera_r02(self):
        self.descritor["contratos"][0]["tipo"] = "outro"
        self.gravar_descritor()
        self.exigir("R02", "tipo")

    def test_04_contratos_que_nao_e_lista_preenchida_gera_r02(self):
        for valor in (None, "x", {}, {"a": 1}, []):
            with self.subTest(valor=valor):
                self.descritor["contratos"] = valor
                self.gravar_descritor()
                self.assertEqual(1, len(self.exigir("R02", "contratos")))

    def test_04_contratos_ausente_gera_uma_r02_mesmo_se_o_esquema_nao_o_exige(self):
        del self.descritor["contratos"]
        self.gravar_descritor()
        sem_exigencia = [campo for campo in ESQUEMA["required"] if campo != "contratos"]
        for obrigatorios in (ESQUEMA["required"], sem_exigencia):
            with self.subTest(obrigatorios=obrigatorios):
                self.gravar_json(self.esquema, {**ESQUEMA, "required": obrigatorios})
                self.assertEqual(1, len(self.exigir("R02", "falta o campo contratos")))

    def test_04_campo_novo_no_esquema_passa_a_ser_cobrado(self):
        self.gravar_json(self.esquema, {**ESQUEMA, "required": [*ESQUEMA["required"], "campo_novo"]})
        self.assertEqual(2, len(self.exigir("R02", "campo_novo")))

    def test_04_esquema_ilegivel_gera_uma_r02_em_nome_do_catalogo(self):
        self.gravar_json(self.bloco / "bloco.json", {**self.descritor, "forma": "outra"})
        listas_invalidas = [json.dumps({**ESQUEMA, "required": valor}) for valor in ("abc", [["x"]])]
        for texto in ("{", "{}", *listas_invalidas):
            with self.subTest(texto=texto):
                self.gravar(self.esquema, texto)
                self.assertEqual(["catalogo"], [v["bloco"] for v in self.exigir("R02", "bloco.schema.json")])

    def test_05_nome_diferente_da_pasta_gera_r03(self):
        self.descritor["nome"] = "diferente"
        self.gravar_descritor()
        self.exigir("R03", "diferente")

    def test_06_versao_nao_semantica_gera_r04(self):
        for versao in ("1.0", "v1.0.0", "01.0.0", "1.0.0\n"):
            with self.subTest(versao=versao):
                self.descritor["versao"] = versao
                self.gravar_descritor()
                self.exigir("R04")

    def test_06_versao_semantica_com_sufixo_e_aceita(self):
        self.descritor["versao"] = "1.0.0-rc.1+abc"
        self.gravar_descritor()
        self.assertEqual([], self.violacoes())

    def test_07_contrato_inexistente_gera_r05(self):
        self.descritor["contratos"][0]["caminho"] = "contrato/falta.json"
        self.gravar_descritor()
        self.exigir("R05", "contrato/falta.json")

    def test_07_caminho_fora_da_pasta_gera_r05(self):
        self.descritor["configuracao"]["esquema"] = "../catalogo/contrato/bloco.schema.json"
        self.gravar_descritor()
        self.exigir("R05", "fora da pasta")

    def test_07_quebra_de_linha_no_caminho_nao_parte_a_violacao_em_duas(self):
        self.descritor["contratos"][0]["caminho"] = "contrato/a\nb.json"
        self.gravar_descritor()
        self.assertEqual(1, len(self.rodar().stdout.splitlines()))

    def test_07_terraform_que_nao_e_pasta_gera_r05(self):
        self.gravar(self.bloco / "terraform/EXCECAO.md", "registro")
        self.descritor["portabilidade"]["excecao"] = EXCECAO
        self.descritor["infraestrutura"]["terraform"] = "bloco.json"
        self.gravar_descritor()
        self.exigir("R05", "não é uma pasta")

    def test_07_contrato_que_nao_e_json_gera_r05(self):
        self.gravar(self.bloco / "contrato/openapi.json", "nada")
        self.exigir("R05", "contrato/openapi.json")

    def test_07_contratos_com_o_mesmo_nome_geram_r05(self):
        self.descritor["contratos"] *= 2
        self.gravar_descritor()
        self.exigir("R05", "api")

    def test_11_terraform_sem_excecao_gera_r07(self):
        self.gravar(self.bloco / "terraform/main.tf", "")
        self.descritor["infraestrutura"]["terraform"] = "terraform"
        self.descritor["portabilidade"]["excecao"] = EXCECAO
        self.gravar_descritor()
        self.exigir("R07", "EXCECAO.md")

        for vazio in ("", " \n\t\n", "\ufeff\n"):
            with self.subTest(vazio=vazio):
                self.gravar(self.bloco / "terraform/EXCECAO.md", vazio)
                self.exigir("R07", "terraform/EXCECAO.md sem conteúdo")

        self.gravar(self.bloco / "terraform/EXCECAO.md", "exceção", "latin-1")
        self.exigir("R07", "terraform/EXCECAO.md não pode ser lido")

        self.gravar(self.bloco / "terraform/EXCECAO.md", "exceção registrada")
        self.assertEqual([], self.violacoes())

        for excecao in (None, {**EXCECAO, "motivo": " "}):
            with self.subTest(excecao=excecao):
                self.descritor["portabilidade"]["excecao"] = excecao
                self.gravar_descritor()
                self.exigir("R07", "motivo")

    def test_12_como_falha_com_campo_vazio_gera_r08(self):
        for campo, vazio in (("modos", []), ("modos", [""]), ("isolamento", " "), ("consumidor_faz", None)):
            with self.subTest(campo=campo, vazio=vazio):
                como_falha = {**self.descritor["como_falha"], campo: vazio}
                self.gravar_json(self.bloco / "bloco.json", {**self.descritor, "como_falha": como_falha})
                self.exigir("R08", campo)

    def test_14_usa_com_bloco_inexistente_gera_r10(self):
        self.descritor["usa"] = ["catalogo", "fantasma"]
        self.gravar_descritor()
        self.assertEqual(1, len(self.exigir("R10", "fantasma")))

    def test_17_descritor_com_marca_de_ordem_de_bytes_e_aceito(self):
        self.gravar_json(self.bloco / "bloco.json", self.descritor, encoding="utf-8-sig")
        self.assertEqual([], self.violacoes())
