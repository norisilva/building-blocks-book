"""Interpreta caminhos, mapas e condições sobre um evento."""

import re

CAMINHO = re.compile(r"[$@](\.[A-Za-z0-9_-]+)+")


class CaminhoAusente(Exception):
    pass


def ler(caminho, evento):
    raiz, *chaves = caminho.split(".")
    valor = evento["data"] if raiz == "$" else evento
    for chave in chaves:
        if not isinstance(valor, dict) or chave not in valor:
            raise CaminhoAusente(f"caminho {caminho} ausente")
        valor = valor[chave]
    return valor


def montar(mapa, evento):
    return {campo: _resolver(forma, evento) for campo, forma in mapa.items()}


def _resolver(forma, evento):
    if isinstance(forma, str):
        return ler(forma, evento)
    if "$constante" in forma:
        return forma["$constante"]
    if "$caminho" in forma:
        try:
            return ler(forma["$caminho"], evento)
        except CaminhoAusente:
            return forma["$padrao"]
    return montar(forma, evento)


def satisfaz(condicao, evento):
    if condicao is None:
        return True
    try:
        return _iguais(ler(condicao["caminho"], evento), condicao["igual"])
    except CaminhoAusente:
        return False


def _iguais(a, b):
    """Igualdade do JSON: em Python, True == 1; em JSON, não."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_iguais(a[chave], b[chave]) for chave in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_iguais, a, b))
    return a == b
