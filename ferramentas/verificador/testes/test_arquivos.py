import shutil

from testes.apoio import CasoComRepositorio


class Arquivos(CasoComRepositorio):
    def test_02_falta_de_arquivo_ou_pasta_gera_r01(self):
        for item in ("ESPEC.md", "README.md", "CHANGELOG.md", "testes/__init__.py",
                     "exemplo/__init__.py", "exemplo/__main__.py"):
            with self.subTest(item=item):
                (self.bloco / item).unlink()
                self.exigir("R01", item)
                self.gravar(self.bloco / item, "")

    def test_02_falta_da_pasta_de_contrato_e_do_descritor_citam_o_que_falta(self):
        shutil.rmtree(self.bloco / "contrato")
        (self.bloco / "bloco.json").unlink()
        detalhes = [v["detalhe"] for v in self.violacoes() if v["regra"] == "R01"]
        self.assertEqual(["falta bloco.json", "falta contrato/"], detalhes)

    def test_08_pacote_so_importa_biblioteca_padrao_e_a_si_mesmo(self):
        modulo = self.bloco / "exemplo/modulo.py"
        self.gravar(modulo, "import json\nimport os.path\nimport exemplo.outro\nfrom exemplo import x\nfrom . import y\n")
        self.assertEqual([], self.violacoes())
        for linha in ("import requests", "from catalogo import x", "import catalogo.modulo",
                      "import testes", "import json, requests"):
            with self.subTest(linha=linha):
                self.gravar(modulo, f"import json\n\ndef f():\n    {linha}\n")
                violacao, = self.exigir("R06", "exemplo/modulo.py:4")
                self.assertEqual(("exemplo/modulo.py", 4), (violacao["arquivo"], violacao["linha"]))

    def test_09_testes_importam_tambem_o_pacote_testes(self):
        teste = self.bloco / "testes/test_x.py"
        self.gravar(teste, "import unittest\nimport testes.apoio\nfrom testes.transporte_falso import X\n"
                           "from exemplo import y\n")
        self.assertEqual([], self.violacoes())
        for linha in ("import requests", "from catalogo import x"):
            with self.subTest(linha=linha):
                self.gravar(teste, linha)
                self.exigir("R06", "testes/test_x.py:1")

    def test_09_exemplos_nao_importam_testes(self):
        self.gravar(self.bloco / "exemplos/uso.py", "import exemplo\nimport testes")
        self.assertEqual(1, len(self.exigir("R06", "exemplos/uso.py:2")))

    def test_10_import_relativo_nao_sobe_alem_do_pacote(self):
        self.gravar(self.bloco / "exemplo/sub/a.py", "from .. import x")
        self.assertEqual([], self.violacoes())
        self.gravar(self.bloco / "exemplo/sub/a.py", "from ...testes import x")
        self.exigir("R06", "exemplo/sub/a.py:1")

    def test_arquivo_python_ilegivel_gera_r06(self):
        for conteudo in (b"def (", b"# \xe7\xe3o", b"\x00"):
            with self.subTest(conteudo=conteudo):
                (self.bloco / "exemplo/ruim.py").write_bytes(conteudo)
                self.exigir("R06", "exemplo/ruim.py")

    def test_expressao_funda_demais_gera_r06_e_as_outras_regras_continuam(self):
        self.gravar(self.bloco / "exemplo/fundo.py", "x=" + "not " * 50_000 + "1")
        self.gravar(self.bloco / "exemplo/ruim.py", "import requests")
        (self.bloco / "README.md").unlink()
        self.assertEqual([("R01", None), ("R06", "exemplo/fundo.py"), ("R06", "exemplo/ruim.py")],
                         [(v["regra"], v.get("arquivo")) for v in self.violacoes()])

    def test_pastas_geradas_nao_sao_percorridas(self):
        for pasta in ("__pycache__", ".terraform", "dados-locais"):
            self.gravar(self.bloco / pasta / "com espaço.py", "import requests")
        self.assertEqual([], self.violacoes())

    def test_13_nome_com_acento_ou_espaco_gera_r09(self):
        for nome in ("ação.txt", "com espaco.txt", "página/a.txt"):
            with self.subTest(nome=nome):
                self.gravar(self.bloco / nome, "")
                self.exigir("R09", nome.split("/")[0])
                (self.bloco / nome).unlink()
                if "/" in nome:
                    (self.bloco / nome).parent.rmdir()

    def test_17_python_acentuado_com_e_sem_marca_e_lido(self):
        for encoding in ("utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                self.gravar(self.bloco / "exemplo/modulo.py", 'import json\nTEXTO = "ação"\n', encoding)
                self.assertEqual([], self.violacoes())
