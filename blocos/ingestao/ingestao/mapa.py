"""Mapa declarativo: move e fixa valores da origem para o domínio."""
import re

CAMINHO = re.compile(r"[$@](\.[A-Za-z0-9_-]+)+")
CAMPO = re.compile(r"[A-Za-z0-9_-]+")
AUSENTE = object()


class ErroDeMapa(Exception):
    """A origem não tem um caminho obrigatório."""


def buscar(caminho, evento):
    raiz, *chaves = caminho.split(".")
    valor = evento.get("data") if raiz == "$" else evento
    for chave in chaves:
        if not isinstance(valor, dict) or chave not in valor:
            return AUSENTE
        valor = valor[chave]
    return valor


def aplicar(mapa, evento):
    return {campo: _resolver(forma, evento) for campo, forma in mapa.items()}


def _resolver(forma, evento):
    if isinstance(forma, str):
        valor = buscar(forma, evento)
        if valor is AUSENTE:
            raise ErroDeMapa(f"caminho ausente na origem: {forma}")
        return valor
    if "$constante" in forma:
        return forma["$constante"]
    if "$caminho" in forma:
        valor = buscar(forma["$caminho"], evento)
        return forma["$padrao"] if valor is AUSENTE else valor
    return aplicar(forma, evento)


def forma_invalida(mapa, campo):
    """Devolve o campo da primeira forma desconhecida, ou None."""
    if not isinstance(mapa, dict) or not mapa:
        return campo
    for nome, forma in mapa.items():
        if not CAMPO.fullmatch(nome):
            return f"{campo}.{nome}"
        invalido = None if _e_folha(forma) else forma_invalida(forma, f"{campo}.{nome}")
        if invalido:
            return invalido
    return None


def e_caminho(valor):
    return isinstance(valor, str) and CAMINHO.fullmatch(valor) is not None


def _e_folha(forma):
    if not isinstance(forma, dict):
        return e_caminho(forma)
    if set(forma) == {"$caminho", "$padrao"}:
        return e_caminho(forma["$caminho"])
    return set(forma) == {"$constante"}
