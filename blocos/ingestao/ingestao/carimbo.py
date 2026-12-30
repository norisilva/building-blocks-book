"""Monta o evento canônico e o de saída. Relógio e sorteio entram por parâmetro."""
import json
import re
import secrets
import uuid

from ingestao.mapa import aplicar, buscar

RASTRO = re.compile(r"00-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-([0-9a-f]{2})")


def identificador(papel, source_origem, id_origem, *extras):
    nome = json.dumps([papel, source_origem, id_origem, *extras], ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, nome))


def instante(momento):
    return momento.strftime("%Y-%m-%dT%H:%M:%SZ")


def canonico(origem, entregas, entrada, assinatura, recebido_em, agora, sortear=secrets.token_hex):
    evento = _derivar(origem, entrada["tipo"], assinatura, agora, sortear)
    evento["id"] = identificador("canonico", origem["source"], origem["id"], assinatura, entrada["topico"])
    assunto = _assunto(entrada.get("assunto"), origem)
    if assunto:
        evento["subject"] = assunto
    evento.update(
        origemtopico=entrada["topico"],
        origemid=origem["id"],
        recebidoem=instante(recebido_em),
        entregas=entregas,
        data=aplicar(entrada["mapa"], origem),
    )
    return evento


def saida(evento_canonico, resposta, tipo, assinatura, agora, sortear=secrets.token_hex):
    evento = _derivar(evento_canonico, tipo, assinatura, agora, sortear)
    evento["id"] = identificador("saida", evento_canonico["source"], evento_canonico["id"])
    for herdado in ("origemtopico", "origemid", "duplicidadeverificada"):
        if herdado in evento_canonico:
            evento[herdado] = evento_canonico[herdado]
    evento["data"] = resposta
    return evento


def _derivar(origem, tipo, assinatura, agora, sortear):
    evento = {
        "specversion": "1.0",
        "source": f"urn:bloco:ingestao:{assinatura}",
        "type": tipo,
        "time": instante(agora),
        "datacontenttype": "application/json",
        "correlacao": _texto(origem, "correlacao") or identificador("correlacao", origem["source"], origem["id"]),
        "traceparent": _novo_trecho(origem.get("traceparent"), sortear),
    }
    assunto = _texto(origem, "subject")
    if assunto:
        evento["subject"] = assunto
    return evento


def _texto(origem, atributo):
    """Atributo de tipo errado conta como ausente: o contrato declara texto."""
    valor = origem.get(atributo)
    return valor if isinstance(valor, str) else None


def _assunto(caminho, origem):
    valor = buscar(caminho, origem) if caminho else None
    if isinstance(valor, (str, int, float)) and not isinstance(valor, bool):
        return str(valor)
    return None


def _novo_trecho(rastro, sortear):
    valido = RASTRO.fullmatch(rastro) if isinstance(rastro, str) else None
    identidade, marcas = valido.groups() if valido else (sortear(16), "01")
    return f"00-{identidade}-{sortear(8)}-{marcas}"
