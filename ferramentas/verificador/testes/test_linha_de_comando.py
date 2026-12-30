import json
import shutil

from testes.apoio import CasoComRepositorio


class LinhaDeComando(CasoComRepositorio):
    def test_01_bloco_correto_tem_saida_vazia_e_codigo_0(self):
        processo = self.rodar()
        self.assertEqual((0, "", ""), (processo.returncode, processo.stdout, processo.stderr))

    def test_15_json_traz_relatorio_e_mesmo_codigo_do_texto(self):
        aprovado = self.rodar("--json")
        self.assertEqual({"aprovado": True, "blocos_verificados": ["catalogo", "exemplo"], "violacoes": []},
                         json.loads(aprovado.stdout))
        self.assertEqual(0, aprovado.returncode)

        (self.bloco / "README.md").unlink()
        reprovado, texto = self.rodar("--json"), self.rodar()
        self.assertFalse(json.loads(reprovado.stdout)["aprovado"])
        self.assertEqual((1, 1), (reprovado.returncode, texto.returncode))
        self.assertRegex(texto.stdout, r"^exemplo: R01: .*README\.md\n$")

    def test_16_raiz_inexistente_sai_com_2(self):
        processo = self.rodar(raiz=self.raiz / "nao-existe")
        self.assertEqual((2, ""), (processo.returncode, processo.stdout))
        self.assertIn("nao-existe", processo.stderr)

    def test_c5_texto_acentuado_sai_igual(self):
        self.gravar(self.bloco / "exemplos/ação.json", "{}")
        self.assertIn("exemplos/ação.json", self.rodar().stdout)
        self.assertIn("exemplos/ação.json", self.rodar("--json").stdout)

    def test_raiz_sem_blocos_e_reprovada_pelo_esquema_ausente(self):
        shutil.rmtree(self.raiz / "blocos")
        processo = self.rodar()
        self.assertEqual(1, processo.returncode)
        self.assertRegex(processo.stdout, r"^catalogo: R02: ")
