"""Como a ferramenta falha: o que não pôde ser lido nunca passa por aprovado."""

import json
import os
import re
from unittest import mock

from testes.apoio import PASTA_DA_FERRAMENTA, CasoComRepositorio
from verificador.regras import r06_imports


class Falhas(CasoComRepositorio):
    def test_pasta_que_nao_pode_ser_listada_gera_r06_e_as_outras_continuam(self):
        self.gravar(self.bloco / "exemplo/sub/a.py", "")
        self.gravar(self.bloco / "exemplo/ruim.py", "import requests")
        listar = os.scandir

        def recusar_sub(caminho):
            if os.path.basename(caminho) == "sub":
                raise PermissionError(13, "sem acesso", str(caminho))
            return listar(caminho)

        with mock.patch("os.scandir", recusar_sub):
            achadas = r06_imports(self.bloco)
        self.assertEqual({"exemplo/ruim.py", "exemplo/sub"}, {v.arquivo for v in achadas})

    def test_um_arquivo_ilegivel_nao_esconde_a_violacao_de_outra_regra(self):
        self.gravar(self.bloco / "bloco.json", "{")
        self.gravar(self.bloco / "exemplo/a.py", "def (")
        self.gravar(self.bloco / "exemplo/b.py", "import requests")
        self.gravar(self.bloco / "com espaco.txt", "")
        self.assertEqual(["R02", "R06", "R06", "R09"], [v["regra"] for v in self.violacoes()])

    def test_contrato_com_marca_de_ordem_de_bytes_e_aceito(self):
        self.gravar_json(self.bloco / "contrato/openapi.json", {"titulo": "ação"}, "utf-8-sig")
        self.assertEqual([], self.violacoes())

    def test_import_montado_em_execucao_escapa_da_r06(self):
        """Limite declarado no README. Se a regra passar a ver isto, atualize o README."""
        self.gravar(self.bloco / "exemplo/a.py",
                    'import importlib\nimportlib.import_module("requests")\n__import__("catalogo")\n')
        self.assertEqual([], self.violacoes())

    def test_relatorio_segue_o_contrato(self):
        esquema = json.loads((PASTA_DA_FERRAMENTA / "contrato/relatorio.schema.json").read_text("utf-8-sig"))
        item = esquema["properties"]["violacoes"]["items"]
        self.gravar(self.bloco / "exemplo/a.py", "import requests")
        (self.bloco / "README.md").unlink()
        relatorio = json.loads(self.rodar("--json").stdout)
        self.assertEqual(set(esquema["required"]), set(relatorio))
        self.assertEqual(2, len(relatorio["violacoes"]))
        for violacao in relatorio["violacoes"]:
            self.assertLessEqual(set(item["required"]), set(violacao))
            self.assertLessEqual(set(violacao), set(item["properties"]))
            self.assertTrue(re.search(item["properties"]["regra"]["pattern"], violacao["regra"]))
