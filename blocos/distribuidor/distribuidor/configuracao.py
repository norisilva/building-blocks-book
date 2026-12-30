"""Lê e valida a configuração. O formato é o de contrato/configuracao.schema.json."""

import json
import math
import re
from urllib.parse import urlsplit

from distribuidor.mapa import CAMINHO

TOPICO = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
NOME = re.compile(r"[a-z][a-z0-9-]*")
TIPO = re.compile(r"[a-z0-9]+(\.[a-z0-9-]+)+\.v[0-9]+")
CAMPO = re.compile(r"[A-Za-z0-9_-]+")
ESPACO_OU_CONTROLE = re.compile(r"[\x00-\x20\x7f]")
MAIOR_QUE_ZERO = math.ulp(0.0)
URL_PADRAO = "http://127.0.0.1:8090"


class ErroDeConfiguracao(Exception):
    pass


def carregar(caminho, url_do_transporte=None):
    try:
        with open(caminho, encoding="utf-8-sig") as arquivo:
            config = json.load(arquivo)
    except (OSError, ValueError) as erro:
        raise ErroDeConfiguracao(f"config: arquivo ilegivel ({type(erro).__name__})") from None
    return validar(config, url_do_transporte)


def validar(config, url_do_transporte=None):
    """Devolve a configuração com os padrões preenchidos ou cita o campo errado."""
    _objeto(config, "", {"assinatura", "origem", "destinos"}, {"transporte", "leitura", "pausa"})
    _padrao(config["assinatura"], TOPICO, "assinatura")
    _objeto(config["origem"], "origem", {"topico"})
    _padrao(config["origem"]["topico"], TOPICO, "origem.topico")
    return {
        **config,
        "transporte": _transporte(config.get("transporte", {}), url_do_transporte),
        "leitura": _numeros(config.get("leitura", {}), "leitura", {
            "max": (10, 1, 100, True), "espera_segundos": (5, 0, 20, False)}),
        "pausa": _pausa(config.get("pausa", {})),
        "destinos": _destinos(config["destinos"], config["origem"]["topico"]),
    }


def _falhar(campo, motivo):
    raise ErroDeConfiguracao(f"{campo or 'config'}: {motivo}")


def _exigir(condicao, campo, motivo):
    if not condicao:
        _falhar(campo, motivo)


def _objeto(valor, campo, obrigatorios, opcionais=frozenset()):
    _exigir(isinstance(valor, dict), campo, "deve ser objeto")
    prefixo = f"{campo}." if campo else ""
    for nome in sorted(obrigatorios - valor.keys()):
        _falhar(prefixo + nome, "campo obrigatorio ausente")
    for nome in valor.keys() - obrigatorios - opcionais:
        _falhar(prefixo + nome, "campo desconhecido")


def _padrao(valor, padrao, campo):
    _exigir(isinstance(valor, str) and padrao.fullmatch(valor), campo, "formato invalido")


def _numeros(valores, campo, regras):
    _objeto(valores, campo, set(), regras.keys())
    prontos = {}
    for nome, (padrao, minimo, maximo, inteiro) in regras.items():
        valor = valores.get(nome, padrao)
        tipos = int if inteiro else (int, float)
        valido = isinstance(valor, tipos) and not isinstance(valor, bool)
        faixa = (f"maior que 0 e ate {maximo}" if minimo == MAIOR_QUE_ZERO
                 else f"entre {minimo} e {maximo}")
        _exigir(valido and minimo <= valor <= maximo, f"{campo}.{nome}",
                f"deve ser numero {'inteiro ' if inteiro else ''}{faixa}")
        prontos[nome] = valor
    return prontos


def _transporte(valores, url_do_ambiente):
    _objeto(valores, "transporte", set(), {"url", "max_entregas", "visibilidade_segundos"})
    url = url_do_ambiente or valores.get("url", URL_PADRAO)
    try:
        partes = urlsplit(url) if isinstance(url, str) else None
        # Ler a porta já recusa a que não é número ou passa de 65535.
        valida = (partes and not ESPACO_OU_CONTROLE.search(url)
                  and partes.scheme in ("http", "https")
                  and partes.hostname and partes.port != 0)
    except ValueError:
        valida = False
    _exigir(valida, "transporte.url",
            "deve ser endereco http ou https, sem espaco e com porta valida")
    limites = {nome: valor for nome, valor in valores.items() if nome != "url"}
    return {"url": url.rstrip("/"), **_numeros(limites, "transporte", {
        "max_entregas": (5, 1, 100, True), "visibilidade_segundos": (30, 0.1, 3600, False)})}


def _pausa(valores):
    # O atraso de uma rejeição no transporte vai até 3600 segundos.
    pausa = _numeros(valores, "pausa", {
        "inicial_segundos": (2, MAIOR_QUE_ZERO, 3600, False),
        "maxima_segundos": (60, MAIOR_QUE_ZERO, 3600, False)})
    _exigir(pausa["inicial_segundos"] <= pausa["maxima_segundos"], "pausa.inicial_segundos",
            "deve ser menor ou igual a pausa.maxima_segundos")
    return pausa


def _destinos(destinos, topico_de_origem):
    _exigir(isinstance(destinos, list) and destinos, "destinos", "deve ter ao menos um destino")
    nomes = set()
    prontos = []
    for indice, destino in enumerate(destinos):
        campo = f"destinos[{indice}]"
        _objeto(destino, campo, {"nome", "topico", "tipo", "mapa"}, {"quando", "sem_assinante"})
        _padrao(destino["nome"], NOME, f"{campo}.nome")
        _exigir(destino["nome"] not in nomes, f"{campo}.nome", "nome repetido")
        nomes.add(destino["nome"])
        _padrao(destino["topico"], TOPICO, f"{campo}.topico")
        _exigir(destino["topico"] != topico_de_origem, f"{campo}.topico",
                "deve ser diferente de origem.topico")
        _padrao(destino["tipo"], TIPO, f"{campo}.tipo")
        if "quando" in destino:
            _objeto(destino["quando"], f"{campo}.quando", {"caminho", "igual"})
            _padrao(destino["quando"]["caminho"], CAMINHO, f"{campo}.quando.caminho")
        politica = destino.get("sem_assinante", "recusar")
        _exigir(politica in ("recusar", "seguir"), f"{campo}.sem_assinante",
                "deve ser recusar ou seguir")
        _mapa(destino["mapa"], f"{campo}.mapa")
        prontos.append({**destino, "sem_assinante": politica})
    return prontos


def _mapa(mapa, campo):
    _exigir(isinstance(mapa, dict) and mapa, campo, "deve ser objeto com ao menos um campo")
    for nome, forma in mapa.items():
        aqui = f"{campo}.{nome}"
        _exigir(CAMPO.fullmatch(nome), aqui, "nome de campo ou forma de mapa desconhecida")
        if isinstance(forma, str):
            _padrao(forma, CAMINHO, aqui)
        elif isinstance(forma, dict) and "$constante" in forma:
            _objeto(forma, aqui, {"$constante"})
        elif isinstance(forma, dict) and "$caminho" in forma:
            _objeto(forma, aqui, {"$caminho", "$padrao"})
            _padrao(forma["$caminho"], CAMINHO, aqui)
        else:
            _mapa(forma, aqui)
