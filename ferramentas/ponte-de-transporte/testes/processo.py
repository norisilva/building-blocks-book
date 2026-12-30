"""Sobe a ponte de verdade, em porta livre e com prefixo próprio, para os testes."""
import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

try:
    import boto3
except ImportError:
    boto3 = None

PASTA = Path(__file__).resolve().parent.parent
EMULADOR = "http://localhost:4566"
SEM_EMULADOR = "http://127.0.0.1:1"


def emulador_responde():
    abridor = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with abridor.open(EMULADOR + "/_localstack/health", timeout=10):
            return True
    except OSError:
        return False


precisa_do_boto3 = unittest.skipUnless(boto3, "boto3 não está instalado neste Python")


def ambiente(**trocas):
    return {**os.environ, "PONTE_PORTA": "0", "PONTE_HOST": "127.0.0.1", "PONTE_ENDPOINT": EMULADOR, **trocas}


def executar(**trocas):
    """Roda até o fim; serve para os casos em que o processo recusa subir."""
    return subprocess.run([sys.executable, "-m", "ponte_de_transporte"], cwd=PASTA, env=ambiente(**trocas),
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


def evento(id_="a-1", **extras):
    return {"specversion": "1.0", "id": id_, "source": "urn:teste", "type": "exemplo.teste.feito.v1", **extras}


class Processo:
    def __init__(self, pasta=PASTA, modulo="ponte_de_transporte", **trocas):
        self.linhas = []
        self._processo = subprocess.Popen(
            [sys.executable, "-m", modulo], cwd=pasta, env=ambiente(**trocas),
            stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.anuncio = self._esperar_anuncio()
        self.porta = self.anuncio["porta"]
        self._leitor = threading.Thread(target=self._ler_stderr, daemon=True)
        self._leitor.start()

    def _esperar_anuncio(self):
        for linha in self._processo.stderr:
            self.linhas.append(linha)
            if json.loads(linha).get("mensagem") == "escutando":
                return json.loads(linha)
        self._processo.wait()
        self._processo.stderr.close()
        raise RuntimeError(f"o processo encerrou sem anunciar a porta: {self.linhas}")

    def _ler_stderr(self):
        for linha in self._processo.stderr:
            self.linhas.append(linha)

    def encerrar(self):
        self._processo.kill()
        self._processo.wait()
        self._leitor.join(5)
        self._processo.stderr.close()

    def pedir(self, metodo, caminho, corpo=None):
        if corpo is not None and not isinstance(corpo, bytes):
            corpo = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        pedido = urllib.request.Request(f"http://127.0.0.1:{self.porta}{caminho}", data=corpo, method=metodo)
        try:
            resposta = urllib.request.urlopen(pedido, timeout=60)
        except urllib.error.HTTPError as erro:
            resposta = erro
        with resposta:
            texto = resposta.read().decode("utf-8")
            return resposta.status, json.loads(texto) if texto else None


def prefixo_novo():
    return "ponte-teste-" + uuid.uuid4().hex[:8]


def apagar_recursos(prefixo):
    from ponte_de_transporte.emulador import conectar
    sns, sqs = conectar(EMULADOR)
    for pagina in sns.get_paginator("list_subscriptions").paginate():
        for assinatura in pagina["Subscriptions"]:
            if f":{prefixo}-" in assinatura["TopicArn"]:
                sns.unsubscribe(SubscriptionArn=assinatura["SubscriptionArn"])
    for pagina in sns.get_paginator("list_topics").paginate():
        for topico in pagina["Topics"]:
            if f":{prefixo}-" in topico["TopicArn"]:
                sns.delete_topic(TopicArn=topico["TopicArn"])
    for url in sqs.list_queues(QueueNamePrefix=prefixo + "-").get("QueueUrls", []):
        sqs.delete_queue(QueueUrl=url)


def conectar_com_ambiente(**variaveis):
    """Monta os clientes com variáveis de ambiente hostis e devolve o ambiente como estava."""
    from unittest import mock

    from ponte_de_transporte.emulador import conectar
    with mock.patch.dict(os.environ, variaveis):
        return conectar(EMULADOR)
