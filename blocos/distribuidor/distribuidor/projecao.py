"""Monta o evento de cada destino. Sem rede: relógio e sorteio vêm por parâmetro."""

import json
import re
import uuid

from distribuidor.mapa import CaminhoAusente, montar, satisfaz

RASTRO = re.compile(r"00-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-([0-9a-f]{2})")


class ErroDeProjecao(Exception):
    """O evento não pode ser projetado, e tentar de novo não resolve."""


def identificador(papel, source_origem, id_origem, *extras):
    nome = json.dumps([papel, source_origem, id_origem, *extras], ensure_ascii=False,
                      separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, nome))


def projetar(origem, config, agora, sortear_hex):
    """Devolve a lista de (destino, evento) dos destinos cuja condição vale."""
    _conferir(origem)
    return [
        (destino, _derivar(origem, destino, config, agora, sortear_hex))
        for destino in config["destinos"]
        if satisfaz(destino.get("quando"), origem)
    ]


def _conferir(origem):
    if not isinstance(origem, dict) or not isinstance(origem.get("data"), dict):
        raise ErroDeProjecao("evento sem data em objeto")
    for atributo in ("id", "source", "type"):
        if not _texto(origem.get(atributo)):
            raise ErroDeProjecao(f"evento com atributo {atributo} ausente ou invalido")


def _texto(valor):
    """Texto não vazio que cabe em UTF-8: o JSON aceita meio par substituto."""
    if not isinstance(valor, str) or not valor:
        return False
    try:
        valor.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _derivar(origem, destino, config, agora, sortear_hex):
    try:
        dados = montar(destino["mapa"], origem)
    except CaminhoAusente as erro:
        raise ErroDeProjecao(f"destino {destino['nome']}: {erro}") from None
    fonte, chave = origem["source"], origem["id"]
    correlacao = origem.get("correlacao")
    derivado = {
        "specversion": "1.0",
        "id": identificador("projecao", fonte, chave, destino["nome"]),
        "source": f"urn:bloco:distribuidor:{config['assinatura']}",
        "type": destino["tipo"],
        "time": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "datacontenttype": "application/json",
        "correlacao": correlacao if _texto(correlacao)
        else identificador("correlacao", fonte, chave),
        "traceparent": _continuar_rastro(origem.get("traceparent"), sortear_hex),
        "origemtopico": config["origem"]["topico"],
        "origemid": chave,
        "data": dados,
    }
    copiados = {nome: origem[nome] for nome in ("subject", "duplicidadeverificada")
                if nome in origem}
    return derivado | copiados


def _continuar_rastro(rastro, sortear_hex):
    valido = RASTRO.fullmatch(rastro) if isinstance(rastro, str) else None
    identidade, marcas = valido.groups() if valido else (sortear_hex(16), "01")
    return f"00-{identidade}-{sortear_hex(8)}-{marcas}"
