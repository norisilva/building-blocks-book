"""Regras do contrato para corpo, evento e parâmetros. Não conhece HTTP nem o provedor."""
import json
import re
from datetime import datetime

LIMITE_DE_NIVEIS = 100  # bem abaixo do limite de recursão do Python, na escrita e na leitura
ATRIBUTOS_OBRIGATORIOS = ("specversion", "id", "source", "type")
ATRIBUTOS_DE_TEXTO = ("subject", "datacontenttype", "correlacao", "traceparent", "origemtopico", "origemid")
ATRIBUTOS_DE_DATA = ("time", "recebidoem")
PADRAO_DE_DATA = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})[Tt]([0-9]{2}:[0-9]{2}):([0-5][0-9]|60)([.][0-9]+)?"
                            r"([Zz]|[+-]([01][0-9]|2[0-3]):[0-5][0-9])")


class Erro(Exception):
    def __init__(self, status, codigo, detalhe):
        super().__init__(detalhe)
        self.status, self.codigo, self.detalhe = status, codigo, detalhe


def invalido(campo, regra):
    return Erro(422, "parametro-invalido", f"{campo} deve ser {regra}")


def numero(corpo, campo, padrao, minimo, maximo, tipos=(int, float)):
    valor = corpo.get(campo, padrao)
    if isinstance(valor, bool) or not isinstance(valor, tipos) or not minimo <= valor <= maximo:
        especie = "inteiro" if tipos is int else "número"
        raise invalido(campo, f"{especie} entre {minimo} e {maximo}")
    return valor


def ler_recibos(corpo):
    recibos = corpo.get("recibos")
    if not isinstance(recibos, list) or not 1 <= len(recibos) <= 100 \
            or not all(isinstance(recibo, str) for recibo in recibos):
        raise invalido("recibos", "lista de 1 a 100 textos")
    return list(dict.fromkeys(recibos))


def passa_do_limite_de_niveis(valor):
    nivel = [valor]
    for _ in range(LIMITE_DE_NIVEIS):
        nivel = [filho for item in nivel if isinstance(item, (dict, list))
                 for filho in (item.values() if isinstance(item, dict) else item)]
    return any(isinstance(item, (dict, list)) for item in nivel)


def decodificar(conteudo):
    """Aceita só JSON que pode ser gravado e devolvido em UTF-8 sem perda."""
    try:
        valor = json.loads(conteudo.decode("utf-8"))
        json.dumps(valor, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise Erro(400, "corpo-malformado", "o corpo não é JSON válido em UTF-8") from None
    if passa_do_limite_de_niveis(valor):
        raise Erro(400, "corpo-malformado", f"o corpo passa de {LIMITE_DE_NIVEIS} níveis de aninhamento")
    return valor


def data_valida(valor):
    achado = PADRAO_DE_DATA.fullmatch(valor) if isinstance(valor, str) else None
    try:
        return bool(achado and datetime.fromisoformat(f"{achado[1]}T{achado[2]}"))
    except ValueError:
        return False


def inteiro_valido(valor):
    """Como no JSON Schema, 2.0 também é inteiro."""
    return not isinstance(valor, bool) and (isinstance(valor, int) or isinstance(valor, float) and valor.is_integer())


REGRAS_OPCIONAIS = {**dict.fromkeys(ATRIBUTOS_DE_TEXTO, lambda valor: isinstance(valor, str)),
                    **dict.fromkeys(ATRIBUTOS_DE_DATA, data_valida),
                    "entregas": inteiro_valido}


def validar_evento(evento):
    if not isinstance(evento, dict):
        raise Erro(400, "evento-invalido", "o evento deve ser um objeto")
    for atributo in ATRIBUTOS_OBRIGATORIOS:
        if not isinstance(evento.get(atributo), str) or not evento[atributo]:
            raise Erro(400, "evento-invalido", f"atributo obrigatório ausente ou inválido: {atributo}")
    if evento["specversion"] != "1.0":
        raise Erro(400, "evento-invalido", "specversion deve ser 1.0")
    for atributo, aceita in REGRAS_OPCIONAIS.items():
        if atributo in evento and not aceita(evento[atributo]):
            raise Erro(400, "evento-invalido", f"atributo opcional com tipo ou formato inválido: {atributo}")
