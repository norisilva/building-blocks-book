"""Lê caminhos do evento e escolhe a primeira regra cuja condição casa."""

AUSENTE = object()


def ler_caminho(evento, caminho):
    """`$.a.b` lê de data; `@.a` lê do envelope. Devolve AUSENTE se a chave não existe."""
    raiz, *chaves = caminho.split(".")
    valor = evento.get("data", AUSENTE) if raiz == "$" else evento
    for chave in chaves:
        if not isinstance(valor, dict) or chave not in valor:
            return AUSENTE
        valor = valor[chave]
    return valor


def iguais(a, b):
    """Igualdade do JSON: ao contrário da do Python, distingue verdadeiro de 1."""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(iguais, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(iguais(a[chave], b[chave]) for chave in a)
    return a == b


def escolher_regra(regras, evento):
    return next((regra for regra in regras if _casa(regra.get("quando"), evento)), None)


def _casa(quando, evento):
    return quando is None or iguais(ler_caminho(evento, quando["caminho"]), quando["igual"])
