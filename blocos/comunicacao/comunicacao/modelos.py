"""Carrega os modelos ao iniciar e preenche o texto de cada canal."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .configuracao import ErroConfiguracao, conferir_modelo, ler_json
from .regras import AUSENTE, ler_caminho

CAMINHO = re.compile(r"[$@](\.[A-Za-z0-9_-]+)+")
MARCADOR = re.compile(r"\{\{((?:(?!\{\{).)*?)\}\}", re.DOTALL)
ASSUNTO = "Assunto:"


class ErroPreenchimento(Exception):
    """O evento não serve para o modelo. A mensagem cita o campo, nunca o valor."""


def valor_como_texto(valor, onde):
    if valor is AUSENTE:
        raise ErroPreenchimento(f"{onde}: campo ausente")
    if isinstance(valor, str):
        return valor
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ErroPreenchimento(f"{onde}: valor nao e texto nem numero")
    return json.dumps(valor)


@dataclass(frozen=True)
class Modelo:
    nome: str
    versao: str
    textos: dict  # canal -> partes: {"corpo": ...} e, em e-mail, {"assunto": ...}

    def preencher(self, canal, evento, limite_sms):
        onde = f"modelo {self.nome}, canal {canal}"

        def trocar(marcador):
            caminho = marcador[1].strip()
            return valor_como_texto(ler_caminho(evento, caminho), f"{onde}, campo {caminho}")

        partes = {parte: MARCADOR.sub(trocar, texto) for parte, texto in self.textos[canal].items()}
        if canal == "sms" and len(partes["corpo"]) > limite_sms:
            raise ErroPreenchimento(f"{onde}: texto acima de {limite_sms} caracteres")
        if re.search(r"[\r\n]", partes.get("assunto", "")):
            raise ErroPreenchimento(f"{onde}: assunto com quebra de linha")
        return partes


def carregar_modelos(config):
    """Lê os modelos citados nas regras e confere os canais que cada regra pede."""
    modelos = {}
    for regra in config["regras"]:
        nome = regra["modelo"]
        if nome not in modelos:
            modelos[nome] = _carregar(Path(config["modelos_dir"], nome), nome)
        for canal in regra["canais"]:
            if canal not in modelos[nome].textos:
                raise ErroConfiguracao(f"regras: o modelo {nome} nao declara o canal {canal}")
    return modelos


def _carregar(pasta, nome):
    descricao = ler_json(pasta / "modelo.json")
    conferir_modelo(descricao, f"{nome}/modelo.json")
    textos = {canal: _ler_partes(pasta / f"{canal}.txt", canal) for canal in descricao["canais"]}
    return Modelo(nome, descricao["versao"], textos)


def _ler_partes(arquivo, canal):
    onde = f"{arquivo.parent.name}/{arquivo.name}"
    try:
        texto = arquivo.read_text(encoding="utf-8-sig").rstrip("\n")
    except (OSError, UnicodeDecodeError) as erro:
        raise ErroConfiguracao(f"{onde}: arquivo ausente ou fora de UTF-8") from erro
    for marcador in MARCADOR.finditer(texto):
        if not CAMINHO.fullmatch(marcador[1].strip()):
            raise ErroConfiguracao(f"{onde}: {marcador[0]} nao e caminho valido")
    if canal != "email":
        return {"corpo": texto}
    primeira, _, resto = texto.partition("\n")
    segunda, _, corpo = resto.partition("\n")
    if not primeira.startswith(ASSUNTO) or segunda.strip():
        raise ErroConfiguracao(f"{onde}: falta a linha '{ASSUNTO}' seguida de linha em branco")
    return {"assunto": primeira.removeprefix(ASSUNTO).strip(), "corpo": corpo}
