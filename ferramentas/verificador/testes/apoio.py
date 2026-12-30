"""Monta repositórios de exemplo em pasta temporária e roda a ferramenta contra eles."""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PASTA_DA_FERRAMENTA = Path(__file__).resolve().parent.parent

ESQUEMA = {
    "required": ["nome", "versao", "estado", "forma", "contratos", "usa",
                 "como_falha", "portabilidade", "infraestrutura"],
    "properties": {
        "estado": {"enum": ["experimental", "estavel"]},
        "forma": {"enum": ["servico-de-rede", "capacidade-orientada-a-eventos"]},
        "contratos": {"items": {"properties": {"tipo": {"enum": ["openapi", "json-schema"]}}}},
    },
}

DESCRITOR = {
    "nome": "exemplo",
    "titulo": "Descrição com acentuação",
    "versao": "1.0.0",
    "estado": "estavel",
    "forma": "servico-de-rede",
    "contratos": [{"nome": "api", "tipo": "openapi", "caminho": "contrato/openapi.json"}],
    "configuracao": {"esquema": None},
    "usa": [],
    "como_falha": {"modos": ["fora do ar"], "isolamento": "nenhum", "consumidor_faz": "espera"},
    "portabilidade": {"excecao": None},
    "infraestrutura": {"terraform": None},
}

EXCECAO = {"provedor": "um", "motivo": "outro", "custo_de_saida": "terceiro"}


class CasoComRepositorio(unittest.TestCase):
    """Cada teste recebe um repositório com um bloco correto, chamado `exemplo`."""

    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        self.raiz = Path(temporaria.name)
        self.bloco = self.raiz / "blocos" / "exemplo"
        self.esquema = self.raiz / "blocos/catalogo/contrato/bloco.schema.json"
        self.descritor = copy.deepcopy(DESCRITOR)
        self.criar_bloco("catalogo", {**DESCRITOR, "nome": "catalogo"})
        self.criar_bloco("exemplo", self.descritor)
        self.gravar_json(self.esquema, ESQUEMA)

    def criar_bloco(self, nome, descritor):
        pasta = self.raiz / "blocos" / nome
        for arquivo in ("ESPEC.md", "README.md", "CHANGELOG.md", "testes/__init__.py",
                        f"{nome}/__init__.py", f"{nome}/__main__.py"):
            self.gravar(pasta / arquivo, "")
        self.gravar_json(pasta / "contrato/openapi.json", {})
        self.gravar_json(pasta / "bloco.json", descritor)

    def gravar(self, caminho, texto, encoding="utf-8"):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding=encoding)

    def gravar_json(self, caminho, valor, encoding="utf-8"):
        self.gravar(caminho, json.dumps(valor, ensure_ascii=False), encoding)

    def gravar_descritor(self):
        self.gravar_json(self.bloco / "bloco.json", self.descritor)

    def rodar(self, *argumentos, raiz=None):
        ambiente = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        return subprocess.run(
            [sys.executable, "-m", "verificador", "--raiz", str(raiz or self.raiz), *argumentos],
            cwd=PASTA_DA_FERRAMENTA, env=ambiente, capture_output=True, encoding="utf-8", timeout=60)

    def violacoes(self):
        """Violações do bloco `exemplo`, lidas da saída real da ferramenta."""
        processo = self.rodar("--json")
        self.assertEqual("", processo.stderr)
        relatorio = json.loads(processo.stdout)
        self.assertEqual(1 if relatorio["violacoes"] else 0, processo.returncode)
        return relatorio["violacoes"]

    def exigir(self, regra, *trechos):
        """Exige que só `regra` seja violada, e que algum detalhe cite cada trecho."""
        achadas = self.violacoes()
        self.assertEqual({regra}, {v["regra"] for v in achadas}, achadas)
        detalhes = "\n".join(v["detalhe"] for v in achadas)
        for trecho in trechos:
            self.assertIn(trecho, detalhes)
        return achadas
