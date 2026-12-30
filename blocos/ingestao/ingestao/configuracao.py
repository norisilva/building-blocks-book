"""Carrega e valida a configuração. Cumpre contrato/configuracao.schema.json."""
import json
import re
from urllib.parse import urlsplit

from ingestao.mapa import e_caminho, forma_invalida

TOPICO = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
TIPO = re.compile(r"[a-z0-9]+(\.[a-z0-9-]+)+\.v[0-9]+")
TRANSPORTE_PADRAO = "http://127.0.0.1:8090"
OBRIGATORIO = object()


class ErroDeConfiguracao(Exception):
    """A mensagem cita o campo errado."""


def carregar(caminho, ambiente):
    try:
        with open(caminho, encoding="utf-8-sig") as arquivo:
            dados = json.load(arquivo)
    except (OSError, ValueError) as erro:
        raise ErroDeConfiguracao(f"arquivo de configuração ilegível: {type(erro).__name__}") from erro
    return validar(dados, ambiente.get("TRANSPORTE_URL"))


def validar(dados, transporte_url=None):
    config = _objeto(dados, "", {
        "assinatura": (_texto(TOPICO), OBRIGATORIO),
        "transporte": (_transporte, {}),
        "entradas": (_entradas, OBRIGATORIO),
        "destino": (_destino, OBRIGATORIO),
        "saida": (_saida, OBRIGATORIO),
        "idempotencia": (_idempotencia, None),
        "leitura": (_leitura, {}),
        "pausa": (_pausa, {}),
    })
    if transporte_url:
        config["transporte"]["url"] = _url(transporte_url, "TRANSPORTE_URL")
    _conferir_regras_entre_campos(config)
    return config


def _objeto(valor, campo, regras):
    """Aplica {chave: (leitor, padrão)}; padrão None deixa a chave ausente como nula."""
    prefixo = f"{campo}." if campo else ""
    _exigir(isinstance(valor, dict), campo or "configuração", "precisa ser um objeto")
    for chave in valor:
        _exigir(chave in regras, prefixo + chave, "campo desconhecido")
    lido = {}
    for chave, (leitor, padrao) in regras.items():
        _exigir(chave in valor or padrao is not OBRIGATORIO, prefixo + chave, "campo obrigatório ausente")
        ausente_sem_padrao = chave not in valor and padrao is None
        lido[chave] = None if ausente_sem_padrao else leitor(valor.get(chave, padrao), prefixo + chave)
    return lido


def _exigir(condicao, campo, problema):
    if not condicao:
        raise ErroDeConfiguracao(f"{campo}: {problema}")


def _texto(padrao):
    def ler(valor, campo):
        _exigir(isinstance(valor, str) and padrao.fullmatch(valor), campo, f"precisa seguir {padrao.pattern}")
        return valor
    return ler


def _numero(minimo, maximo, tipos=(int, float)):
    def ler(valor, campo):
        valido = isinstance(valor, tipos) and not isinstance(valor, bool) and minimo <= valor <= maximo
        _exigir(valido, campo, f"precisa ser número entre {minimo} e {maximo}")
        return valor
    return ler


def _opcao(*opcoes):
    def ler(valor, campo):
        _exigir(valor in opcoes, campo, f"precisa ser um de {', '.join(opcoes)}")
        return valor
    return ler


def _url(valor, campo):
    try:
        partes = urlsplit(valor) if isinstance(valor, str) and valor.isascii() else None
        valida = partes and partes.scheme in ("http", "https") and partes.hostname and partes.port != 0
    except ValueError:
        valida = False
    _exigir(valida, campo, "precisa ser uma URL http ou https")
    return valor.rstrip("/")


def _caminho(valor, campo):
    _exigir(e_caminho(valor), campo, "precisa ser um caminho, como $.a.b")
    return valor


def _mapa(valor, campo):
    invalido = forma_invalida(valor, campo)
    _exigir(invalido is None, invalido, "forma de mapa desconhecida")
    return valor


def _transporte(valor, campo):
    return _objeto(valor, campo, {
        "url": (_url, TRANSPORTE_PADRAO),
        "max_entregas": (_numero(1, 100, int), 5),
        "visibilidade_segundos": (_numero(0.1, 3600), 30),
    })


def _entradas(valor, campo):
    _exigir(isinstance(valor, list) and valor, campo, "precisa ter ao menos uma entrada")
    regras = {
        "topico": (_texto(TOPICO), OBRIGATORIO),
        "tipo": (_texto(TIPO), OBRIGATORIO),
        "assunto": (_caminho, None),
        "mapa": (_mapa, OBRIGATORIO),
    }
    return [_objeto(item, f"{campo}[{i}]", regras) for i, item in enumerate(valor)]


def _destino(valor, campo):
    destino = _objeto(valor, campo, {
        "url": (_endereco_exato, OBRIGATORIO),
        "saude_url": (_endereco_exato, None),
        "tempo_limite_segundos": (_numero(0.01, 3600), 5),
    })
    if destino["saude_url"] is None:
        partes = urlsplit(destino["url"])
        destino["saude_url"] = f"{partes.scheme}://{partes.netloc}/saude"
    return destino


def _endereco_exato(valor, campo):
    """A rota do produto é usada como veio; só as URLs base perdem a barra final."""
    _url(valor, campo)
    return valor


def _saida(valor, campo):
    return _objeto(valor, campo, {
        "topico": (_texto(TOPICO), OBRIGATORIO),
        "tipo": (_texto(TIPO), OBRIGATORIO),
        "sem_assinante": (_opcao("recusar", "seguir"), "recusar"),
    })


def _idempotencia(valor, campo):
    return _objeto(valor, campo, {
        "url": (_url, OBRIGATORIO),
        "reserva_segundos": (_numero(0.1, 3600), 60),
        "validade_segundos": (_numero(1, 2592000), 86400),
        "tempo_limite_segundos": (_numero(0.01, 3600), 2),
        "se_indisponivel": (_opcao("recusar", "seguir"), "recusar"),
    })


def _leitura(valor, campo):
    return _objeto(valor, campo, {
        "max": (_numero(1, 100, int), 10),
        "espera_segundos": (_numero(0, 20), 1),
    })


def _pausa(valor, campo):
    return _objeto(valor, campo, {
        "inicial_segundos": (_numero(0.01, 3600), 2),
        "maxima_segundos": (_numero(0.01, 3600), 60),
    })


def _conferir_regras_entre_campos(config):
    visibilidade = config["transporte"]["visibilidade_segundos"]
    _exigir(config["destino"]["tempo_limite_segundos"] < visibilidade,
            "destino.tempo_limite_segundos", "precisa ser menor que transporte.visibilidade_segundos")
    if config["idempotencia"]:
        _exigir(config["idempotencia"]["reserva_segundos"] >= visibilidade,
                "idempotencia.reserva_segundos", "não pode ser menor que transporte.visibilidade_segundos")
    _exigir(config["pausa"]["inicial_segundos"] <= config["pausa"]["maxima_segundos"],
            "pausa.inicial_segundos", "não pode ser maior que pausa.maxima_segundos")
    usados = {config["saida"]["topico"]}
    for i, entrada in enumerate(config["entradas"]):
        _exigir(entrada["topico"] not in usados, f"entradas[{i}].topico", "repetido ou igual ao de saida")
        usados.add(entrada["topico"])
