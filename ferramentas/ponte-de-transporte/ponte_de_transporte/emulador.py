"""Clientes do provedor, presos ao emulador desta máquina."""
import os
import re
from urllib.parse import urlsplit

HOSTS_LOCAIS = ("localhost", "127.0.0.1", "::1")
CREDENCIAL_FICTICIA = "teste"
REGIAO = "us-east-1"


class EnderecoRecusado(ValueError):
    pass


def conferir_endereco(endereco):
    """Aceita só http(s)://host-local[:porta], sem caminho, usuário nem outra parte."""
    achado = re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", endereco)
    if not achado or not 1 <= int(achado[1] or 80) <= 65535:
        raise EnderecoRecusado("PONTE_ENDPOINT deve ser http://localhost, 127.0.0.1 ou [::1], com porta opcional")
    return endereco


def barrar_externo(request, **_):
    """Segunda barreira: confere o host de cada pedido no momento do envio."""
    if urlsplit(request.url).hostname not in HOSTS_LOCAIS:
        raise EnderecoRecusado("pedido para fora do emulador")


def esquecer_ambiente():
    """Tira deste processo toda variável do provedor e aponta os arquivos de perfil para o vazio."""
    for nome in [nome for nome in os.environ if nome.upper().startswith("AWS_")]:
        del os.environ[nome]
    os.environ.update(AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull)


def conectar(endereco):
    """Devolve os clientes de SNS e SQS, sem ler credencial, perfil ou proxy do ambiente."""
    conferir_endereco(endereco)
    import boto3
    from botocore.config import Config
    esquecer_ambiente()
    opcoes = Config(connect_timeout=3, read_timeout=30, retries={"total_max_attempts": 1},
                    proxies={}, max_pool_connections=64)
    sessao = boto3.session.Session(aws_access_key_id=CREDENCIAL_FICTICIA,
                                   aws_secret_access_key=CREDENCIAL_FICTICIA, region_name=REGIAO)
    clientes = [sessao.client(servico, endpoint_url=endereco, config=opcoes) for servico in ("sns", "sqs")]
    for cliente in clientes:
        cliente.meta.events.register("before-send", barrar_externo)
    return clientes
