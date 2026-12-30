"""O produto só importa a biblioteca padrão e o próprio pacote, e a decisão não abre arquivo nem conexão."""
import ast
import sys
import unittest
from pathlib import Path

DESAFIO = Path(__file__).resolve().parent.parent
PRODUTO = DESAFIO / "esqueleto" / "produto"
SOLUCAO = DESAFIO / "solucao-de-referencia" / "decisao.py"
PERMITIDOS = sys.stdlib_module_names | {"produto"}
# Carregam módulo por nome ou caminho, fora do alcance da leitura dos imports.
CARGA_DINAMICA = {"importlib", "imp", "runpy", "pkgutil", "zipimport"}
# O que decisao.py pode importar: módulos de cálculo, que não abrem arquivo nem conexão.
MODULOS_DE_CALCULO = {
    "__future__", "collections", "copy", "dataclasses", "datetime", "decimal", "enum", "fractions",
    "functools", "itertools", "math", "operator", "re", "string", "typing", "unicodedata",
}
# Abrem arquivo ou executam código que a leitura da árvore não alcança.
NOMES_PROIBIDOS = {"open", "eval", "exec", "compile", "__import__", "__builtins__"}


def importacoes_proibidas(codigo):
    proibidas = []
    for no in ast.walk(ast.parse(codigo)):
        if isinstance(no, ast.Import):
            nomes = [apelido.name for apelido in no.names]
        elif isinstance(no, ast.ImportFrom):
            # Um ponto é o próprio pacote; dois ou mais saem dele.
            nomes = [no.module] if no.level == 0 else ["." * no.level] if no.level > 1 else []
        elif isinstance(no, ast.Name) and no.id == "__import__":
            nomes = ["__import__"]
        else:
            continue
        for nome in nomes:
            raiz = nome.partition(".")[0]
            if raiz not in PERMITIDOS or raiz in CARGA_DINAMICA:
                proibidas.append(nome)
    return proibidas


def acessos_externos(codigo):
    """O que, no código da decisão, pode abrir arquivo ou conexão. Pega descuido, não quem quer burlar."""
    acessos = []
    for no in ast.walk(ast.parse(codigo)):
        if isinstance(no, ast.Import):
            acessos += [apelido.name for apelido in no.names if not _e_de_calculo(apelido.name)]
        elif isinstance(no, ast.ImportFrom):
            modulo = "." * no.level + (no.module or "")
            acessos += [] if _e_de_calculo(modulo) else [modulo]
        elif isinstance(no, ast.Name) and no.id in NOMES_PROIBIDOS:
            acessos.append(no.id)
    return acessos


def _e_de_calculo(modulo):
    return modulo.partition(".")[0] in MODULOS_DE_CALCULO


class TestFronteira(unittest.TestCase):
    def test_produto_nao_importa_bloco_nem_ferramenta(self):
        arquivos = sorted(PRODUTO.rglob("*.py"))
        self.assertIn(PRODUTO / "decisao.py", arquivos)
        for arquivo in [*arquivos, SOLUCAO]:
            with self.subTest(arquivo=arquivo.name):
                self.assertEqual(importacoes_proibidas(arquivo.read_text(encoding="utf-8-sig")), [])

    def test_a_conferencia_reconhece_o_que_e_proibido(self):
        for codigo in (
            "import ingestao", "from idempotencia.armazem import X", "import json, catalogo",
            "from .. import x", "import importlib", "def f():\n    import comunicacao",
            "__import__('distribuidor')",
        ):
            with self.subTest(codigo=codigo):
                self.assertEqual(len(importacoes_proibidas(codigo)), 1)

    def test_a_conferencia_aceita_biblioteca_padrao_e_o_proprio_pacote(self):
        codigo = "import json\nfrom http.server import X\nfrom . import decisao\nfrom produto.decisao import Y"
        self.assertEqual(importacoes_proibidas(codigo), [])

    def test_decidir_nao_abre_arquivo_nem_conexao(self):
        for arquivo in (PRODUTO / "decisao.py", SOLUCAO):
            with self.subTest(arquivo=arquivo.parent.name):
                self.assertEqual(acessos_externos(arquivo.read_text(encoding="utf-8-sig")), [])

    def test_a_conferencia_reconhece_arquivo_e_conexao(self):
        for codigo, previstos in (
            ("import socket, urllib.request", ["socket", "urllib.request"]),
            ("def decidir(pedido):\n    return open('x')", ["open"]),
            ("ler = open", ["open"]),
            ("def decidir(pedido):\n    from pathlib import Path", ["pathlib"]),
            ("from http.client import HTTPConnection", ["http.client"]),
            ("import os, sqlite3", ["os", "sqlite3"]),
            ("from . import servidor", ["."]),
            ("eval('1')", ["eval"]),
        ):
            with self.subTest(codigo=codigo):
                self.assertEqual(acessos_externos(codigo), previstos)

    def test_a_conferencia_aceita_modulo_de_calculo(self):
        codigo = "import re\nfrom decimal import Decimal\nfrom collections.abc import Mapping"
        self.assertEqual(acessos_externos(codigo), [])


if __name__ == "__main__":
    unittest.main()
