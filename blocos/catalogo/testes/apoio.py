"""Apoio dos testes: descritores de exemplo e o processo do catálogo."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PASTA_DO_BLOCO = Path(__file__).resolve().parent.parent
PRAZO = 15


def descritor(nome, **mudancas):
    base = {
        "esquema": "bloco/1",
        "nome": nome,
        "titulo": nome.capitalize(),
        "versao": "1.0.0",
        "estado": "estavel",
        "proposito": f"Capacidade {nome} de exemplo.",
        "forma": "servico-de-rede",
        "time_responsavel": {"nome": "Time de exemplo", "contato": "time-exemplo@example.com"},
        "palavras_chave": [],
        "contratos": [{"nome": "api", "tipo": "openapi", "caminho": "contrato/openapi.json"}],
        "como_rodar": f"python -m {nome}",
        "saude": "/saude",
        "usa": [],
        "como_falha": {"modos": ["fora do ar"], "isolamento": "Não se propaga.", "consumidor_faz": "Espera."},
        "portabilidade": {"modo_local_depende_de_provedor": False, "excecao": None},
        "infraestrutura": {"terraform": None},
    }
    return {**base, **mudancas}


def gravar_json(caminho, conteudo, codificacao="utf-8"):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(conteudo, ensure_ascii=False), encoding=codificacao)


def gravar_bloco(raiz, nome, codificacao="utf-8", **mudancas):
    pasta = raiz / nome
    gravar_json(pasta / "bloco.json", descritor(nome, **mudancas), codificacao)
    gravar_json(pasta / "contrato" / "openapi.json", {"openapi": "3.1.0", "info": {"title": f"Descrição de {nome}"}})
    return pasta


class ComRaizes(unittest.TestCase):
    """Dá a cada teste duas raízes vazias em diretório temporário."""

    def setUp(self):
        temporario = tempfile.TemporaryDirectory()
        self.addCleanup(temporario.cleanup)
        self.raizes = [Path(temporario.name) / nome for nome in ("a", "b")]
        for raiz in self.raizes:
            raiz.mkdir()

    def gravar_cenario(self):
        gravar_bloco(self.raizes[0], "repeticao", titulo="Idempotência",
                     palavras_chave=["duplicidade", "reentrega"], quando_usar="Quando a mensagem pode chegar de novo.")
        gravar_bloco(self.raizes[0], "envio", forma="capacidade-orientada-a-eventos",
                     palavras_chave=["enviar", "tópico", "contábil"])
        gravar_bloco(self.raizes[1], "aviso", forma="capacidade-orientada-a-eventos",
                     palavras_chave=["enviar", "sms"])

    def iniciar(self, *argumentos, **variaveis):
        ambiente = {**os.environ, "CATALOGO_PORTA": "0", "CATALOGO_HOST": "127.0.0.1",
                    "CATALOGO_RAIZES": os.pathsep.join(map(str, self.raizes)), **variaveis}
        processo = Processo(argumentos, ambiente)
        self.addCleanup(processo.encerrar)
        return processo


class Processo:
    """O catálogo em execução. O stderr é lido em linha de execução à parte."""

    def __init__(self, argumentos, ambiente):
        self._popen = subprocess.Popen(
            [sys.executable, "-m", "catalogo", *argumentos], cwd=PASTA_DO_BLOCO, env=ambiente,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.linhas_de_log = []
        self._anuncio = None
        self._anunciado = threading.Event()
        self._leitor = threading.Thread(target=self._ler_stderr, daemon=True)
        self._leitor.start()

    def _ler_stderr(self):
        for linha in self._popen.stderr:
            self.linhas_de_log.append(linha)
            if b'"escutando"' in linha:
                self._anuncio = json.loads(linha)
                self._anunciado.set()
        self._anunciado.set()

    @property
    def anuncio(self):
        self._anunciado.wait(PRAZO)
        if self._anuncio is None:
            raise AssertionError(f"sem linha de anúncio: {self.linhas_de_log}")
        return self._anuncio

    def obter(self, caminho):
        """Devolve status, tipo do conteúdo e corpo."""
        endereco = f"http://127.0.0.1:{self.anuncio['porta']}{caminho}"
        try:
            resposta = urllib.request.urlopen(endereco, timeout=PRAZO)
        except urllib.error.HTTPError as erro:
            resposta = erro
        with resposta:
            return resposta.status, resposta.headers["Content-Type"], json.loads(resposta.read())

    def trocar(self, *linhas):
        """Escreve as linhas, fecha o stdin e devolve o stdout e o código de saída."""
        entrada = b"".join((linha if isinstance(linha, bytes) else json.dumps(linha).encode()) + b"\n"
                           for linha in linhas)
        self._popen.stdin.write(entrada)
        self._popen.stdin.close()
        saida = self._popen.stdout.read()
        return saida, self.esperar()

    def esperar(self):
        codigo = self._popen.wait(PRAZO)
        self._leitor.join(PRAZO)
        return codigo

    def encerrar(self):
        if self._popen.poll() is None:
            self._popen.kill()
        self.esperar()
        for cano in (self._popen.stdin, self._popen.stdout, self._popen.stderr):
            cano.close()
