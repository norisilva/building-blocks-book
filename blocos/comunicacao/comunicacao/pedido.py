"""Monta o pedido de envio de cada canal como evento derivado da origem."""

import json
import re
import secrets
import uuid

from .modelos import valor_como_texto
from .registro import BLOCO, agora
from .regras import AUSENTE, ler_caminho

RASTRO = re.compile(r"00-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-([0-9a-f]{2})")


def identificador(papel, source_origem, id_origem, *extras):
    nome = json.dumps([papel, source_origem, id_origem, *extras], ensure_ascii=False, separators=(",", ":"))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, nome))


def montar_pedidos(config, modelos, regra, origem):
    """Um evento por canal que tem destinatário. Preenche todos antes de devolver."""
    modelo = modelos[regra["modelo"]]
    pedidos = []
    for canal in regra["canais"]:
        destinatario = _ler_destinatario(config["destinatarios"][canal], modelo.nome, canal, origem)
        if destinatario:
            partes = modelo.preencher(canal, origem, config["limites"]["sms_caracteres"])
            dados = {"canal": canal, "destinatario": destinatario, **partes,
                     "modelo": modelo.nome, "versao_modelo": modelo.versao}
            pedidos.append(_derivar(config, origem, dados))
    return pedidos


def _ler_destinatario(caminho, modelo, canal, origem):
    valor = ler_caminho(origem, caminho)
    if valor is AUSENTE or valor is None:
        return ""
    return valor_como_texto(valor, f"modelo {modelo}, canal {canal}, destinatario {caminho}")


def _derivar(config, origem, dados):
    source, id_origem = origem["source"], origem["id"]
    copiados = {nome: origem[nome] for nome in ("subject", "duplicidadeverificada")
                if origem.get(nome) is not None}
    correlacao = origem.get("correlacao")
    if not isinstance(correlacao, str) or not correlacao:
        correlacao = identificador("correlacao", source, id_origem)
    return {
        "specversion": "1.0",
        "id": identificador(BLOCO, source, id_origem, dados["modelo"], dados["canal"]),
        "source": f"urn:bloco:{BLOCO}:{config['assinatura']}",
        "type": config["saida"]["tipo"],
        "time": agora(),
        "datacontenttype": "application/json",
        **copiados,
        "correlacao": correlacao,
        "traceparent": _novo_trecho(origem.get("traceparent")),
        "origemtopico": config["origem"]["topico"],
        "origemid": id_origem,
        "data": dados,
    }


def _novo_trecho(traceparent):
    valido = isinstance(traceparent, str) and RASTRO.fullmatch(traceparent)
    rastro, marcas = valido.groups() if valido else (_hexadecimal(16), "01")
    return f"00-{rastro}-{_hexadecimal(8)}-{marcas}"


def _hexadecimal(octetos):
    """Sorteia um identificador diferente de zero."""
    return f"{secrets.randbelow(256 ** octetos - 1) + 1:0{octetos * 2}x}"
