"""Lê o arquivo de configuração, confere contra o esquema do contrato e aplica os padrões."""

import copy
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

ESQUEMA = Path(__file__).resolve().parents[1] / "contrato" / "configuracao.schema.json"
TIPOS = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float)}


class ErroConfiguracao(Exception):
    """Configuração ou modelo inválido; a mensagem diz onde."""


def ler_json(caminho):
    try:
        return json.loads(Path(caminho).read_text(encoding="utf-8-sig"))
    except OSError as erro:
        raise ErroConfiguracao(f"{caminho}: arquivo ausente ou ilegivel") from erro
    except ValueError as erro:
        raise ErroConfiguracao(f"{caminho}: nao e JSON em UTF-8") from erro


def carregar(caminho, ambiente):
    config = ler_json(caminho)
    esquema = ler_json(ESQUEMA)
    conferir(config, esquema, esquema["$defs"], "configuracao")
    if ambiente.get("TRANSPORTE_URL"):
        config["transporte"]["url"] = ambiente["TRANSPORTE_URL"]
    _conferir_relacoes(config)
    config["modelos_dir"] = str(Path(caminho).resolve().parent / config["modelos_dir"])
    return config


def conferir_modelo(descricao, onde):
    definicoes = ler_json(ESQUEMA)["$defs"]
    conferir(descricao, definicoes["modelo_json"], definicoes, onde)


def _conferir_relacoes(config):
    if not _endereco_valido(config["transporte"]["url"]):
        raise ErroConfiguracao("transporte.url: precisa ser um endereco http")
    if config["saida"]["topico"] == config["origem"]["topico"]:
        raise ErroConfiguracao("saida.topico: precisa ser diferente de origem.topico")
    if config["pausa"]["inicial_segundos"] > config["pausa"]["maxima_segundos"]:
        raise ErroConfiguracao("pausa.inicial_segundos: maior que maxima_segundos")
    for indice, regra in enumerate(config["regras"]):
        for canal in regra["canais"]:
            if canal not in config["destinatarios"]:
                raise ErroConfiguracao(f"destinatarios.{canal}: falta o caminho usado em regras[{indice}]")


def _endereco_valido(url):
    """Só ASCII visível, com host, porta numérica e sem credencial."""
    if not re.fullmatch(r"https?://[!-~]+", url):
        return False
    try:
        partes = urlsplit(url)
        partes.port  # a leitura lança ValueError se a porta não é válida
    except ValueError:
        return False
    return bool(partes.hostname) and "@" not in partes.netloc


def conferir(valor, esquema, definicoes, onde):
    """Aplica o subconjunto de JSON Schema que o contrato usa e preenche os padrões."""
    if "$ref" in esquema:
        conferir(valor, definicoes[esquema["$ref"].rsplit("/", 1)[-1]], definicoes, onde)
    tipo = esquema.get("type")
    if tipo and (not isinstance(valor, TIPOS[tipo]) or isinstance(valor, bool)):
        raise ErroConfiguracao(f"{onde}: esperado {tipo}")
    if "enum" in esquema and valor not in esquema["enum"]:
        raise ErroConfiguracao(f"{onde}: aceita {', '.join(esquema['enum'])}")
    if tipo == "object":
        _conferir_objeto(valor, esquema, definicoes, onde)
    elif tipo == "array":
        _conferir_lista(valor, esquema, definicoes, onde)
    elif tipo == "string":
        if "pattern" in esquema and not re.fullmatch(esquema["pattern"], valor):
            raise ErroConfiguracao(f"{onde}: fora do padrao {esquema['pattern']}")
        if len(valor) < esquema.get("minLength", 0):
            raise ErroConfiguracao(f"{onde}: vazio")
    elif tipo in ("integer", "number"):
        _conferir_numero(valor, esquema, onde)


def _conferir_objeto(valor, esquema, definicoes, onde):
    propriedades = esquema.get("properties", {})
    for campo in valor:
        if campo not in propriedades and esquema.get("additionalProperties") is False:
            raise ErroConfiguracao(f"{onde}.{campo}: campo desconhecido")
    for campo in esquema.get("required", []):
        if campo not in valor:
            raise ErroConfiguracao(f"{onde}.{campo}: campo obrigatorio ausente")
    if len(valor) < esquema.get("minProperties", 0):
        raise ErroConfiguracao(f"{onde}: vazio")
    for campo, regra in propriedades.items():
        if campo not in valor and "default" in regra:
            valor[campo] = copy.deepcopy(regra["default"])
        if campo in valor:
            conferir(valor[campo], regra, definicoes, f"{onde}.{campo}")


def _conferir_lista(valor, esquema, definicoes, onde):
    if len(valor) < esquema.get("minItems", 0):
        raise ErroConfiguracao(f"{onde}: vazia")
    for indice, item in enumerate(valor):
        conferir(item, esquema["items"], definicoes, f"{onde}[{indice}]")
        if esquema.get("uniqueItems") and item in valor[:indice]:
            raise ErroConfiguracao(f"{onde}[{indice}]: repetido")


def _conferir_numero(valor, esquema, onde):
    # Comparações escritas pelo lado válido, para que NaN também seja recusado.
    if not (esquema.get("minimum", float("-inf")) <= valor <= esquema.get("maximum", float("inf"))
            and valor > esquema.get("exclusiveMinimum", float("-inf"))):
        raise ErroConfiguracao(f"{onde}: fora do intervalo aceito")
