"""Teste do testar.py. Rode na raiz: python -m unittest test_testar"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import testar

PASSA = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n"
FALHA = PASSA.replace("assertTrue", "assertFalse")
PULA = PASSA.replace("    def test_x", "    @unittest.skip('sem dependência')\n    def test_x")
VAZIO = ""
# Só passa se a pasta vizinha estiver rodando ao mesmo tempo.
ENCONTRO = """import time, unittest
from pathlib import Path
class T(unittest.TestCase):
    def test_x(self):
        Path("chegou").touch()
        limite = time.monotonic() + 30
        while not Path("../{vizinha}/chegou").exists():
            self.assertLess(time.monotonic(), limite)
            time.sleep(0.05)
        time.sleep(0.3)
        Path("terminou").touch()
"""
# Só passa se as outras pastas já tiverem terminado.
SOZINHA = """import unittest
from pathlib import Path
class T(unittest.TestCase):
    def test_x(self):
        self.assertTrue(Path("../blocos/a/terminou").exists() and Path("../blocos/b/terminou").exists())
"""


class TesteTestar(unittest.TestCase):
    def setUp(self):
        temporario = tempfile.TemporaryDirectory()
        self.addCleanup(temporario.cleanup)
        self.raiz = Path(temporario.name)

    def criar(self, pasta, conteudo):
        testes = self.raiz / pasta / "testes"
        testes.mkdir(parents=True)
        (testes / "__init__.py").write_text("", encoding="utf-8")
        (testes / "test_x.py").write_text(conteudo, encoding="utf-8")

    def rodar(self):
        codigo = "import sys, testar; from pathlib import Path; sys.exit(testar.principal(Path(sys.argv[1])))"
        return subprocess.run(
            [sys.executable, "-c", codigo, str(self.raiz)],
            cwd=Path(testar.__file__).parent, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )

    def test_ordem_e_codigo_zero_quando_todas_passam(self):
        for pasta in ("desafio", "executar", "ferramentas/a", "blocos/b", "blocos/a"):
            self.criar(pasta, PASSA)
        (self.raiz / "blocos" / "__pycache__").mkdir()
        resultado = self.rodar()
        self.assertEqual(
            resultado.stdout.splitlines(),
            ["blocos/a ok", "blocos/b ok", "ferramentas/a ok", "executar ok", "desafio ok"],
        )
        self.assertEqual(resultado.returncode, 0)

    def test_falha_nao_interrompe_e_devolve_um(self):
        self.criar("blocos/a", FALHA)
        self.criar("executar", PASSA)
        self.criar("desafio", PASSA)
        resultado = self.rodar()
        self.assertEqual(resultado.stdout.splitlines(), ["blocos/a falhou", "executar ok", "desafio ok"])
        self.assertIn("AssertionError", resultado.stderr)
        self.assertEqual(resultado.returncode, 1)

    def test_mostra_quantos_testes_foram_pulados(self):
        self.criar("blocos/a", PULA)
        self.criar("executar", PASSA)
        self.criar("desafio", PASSA)
        resultado = self.rodar()
        self.assertEqual(resultado.stdout.splitlines(), ["blocos/a ok (pulados: 1)", "executar ok", "desafio ok"])
        self.assertEqual(resultado.returncode, 0)

    def test_pastas_rodam_ao_mesmo_tempo_e_o_desafio_roda_depois(self):
        self.criar("blocos/a", ENCONTRO.format(vizinha="b"))
        self.criar("blocos/b", ENCONTRO.format(vizinha="a"))
        self.criar("executar", PASSA)
        self.criar("desafio", SOZINHA)
        resultado = self.rodar()
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_pasta_sem_testes_ou_com_zero_testes_falha(self):
        (self.raiz / "blocos" / "a").mkdir(parents=True)
        self.criar("blocos/b", VAZIO)
        resultado = self.rodar()
        self.assertEqual(
            resultado.stdout.splitlines(),
            ["blocos/a falhou", "blocos/b falhou", "executar falhou", "desafio falhou"],
        )
        self.assertEqual(resultado.returncode, 1)


if __name__ == "__main__":
    unittest.main()
