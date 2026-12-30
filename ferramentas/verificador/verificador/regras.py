"""Uma função por regra: recebe a pasta do bloco e devolve as violações.

Regra nova é função nova em `REGRAS`. Nenhuma regra conhece outra.
"""

import ast
import json
import os
import re
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

PASTAS_IGNORADAS = {"__pycache__", ".terraform", "dados-locais"}
CAMINHO_DO_ESQUEMA = "catalogo/contrato/bloco.schema.json"
CAMPOS_DA_EXCECAO = ("provedor", "motivo", "custo_de_saida")
CAMPOS_DE_COMO_FALHA = ("modos", "isolamento", "consumidor_faz")

_NUMERO = r"(0|[1-9]\d*)"
_PRE = r"(0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
VERSAO_SEMANTICA = re.compile(
    rf"{_NUMERO}\.{_NUMERO}\.{_NUMERO}(-{_PRE}(\.{_PRE})*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?", re.ASCII)


@dataclass(frozen=True)
class Violacao:
    bloco: str
    regra: str
    detalhe: str
    arquivo: str | None = None
    linha: int | None = None


class ArquivoInvalido(Exception):
    """O arquivo não pode ser lido ou não tem o formato esperado."""


@dataclass(frozen=True)
class Esquema:
    """O que a R02 cobra, lido do contrato do catálogo."""

    obrigatorios: list
    estados: list
    formas: list
    tipos_de_contrato: list


def listar_blocos(pasta_blocos):
    if not pasta_blocos.is_dir():
        return []
    return sorted((p for p in pasta_blocos.iterdir()
                   if p.is_dir() and not p.name.startswith(".") and p.name not in PASTAS_IGNORADAS),
                  key=lambda p: p.name)


def verificar_esquema(pasta_blocos):
    """Acusa uma só vez, em nome do catálogo, o esquema que a R02 não consegue ler."""
    try:
        _ler_esquema(pasta_blocos)
    except ArquivoInvalido as erro:
        return [Violacao("catalogo", "R02", str(erro), "contrato/bloco.schema.json")]
    return []


def r01_estrutura(pasta):
    nome = pasta.name
    arquivos = ("bloco.json", "ESPEC.md", "README.md", "CHANGELOG.md", "testes/__init__.py",
                f"{nome}/__init__.py", f"{nome}/__main__.py")
    faltas = [a for a in arquivos if not (pasta / a).is_file()]
    if not (pasta / "contrato").is_dir():
        faltas.append("contrato/")
    return [Violacao(nome, "R01", f"falta {falta}") for falta in faltas]


def r02_descritor(pasta):
    try:
        esquema = _ler_esquema(pasta.parent)
    except ArquivoInvalido:
        return []  # verificar_esquema já acusa
    try:
        descritor = _ler_objeto(pasta / "bloco.json")
    except ArquivoInvalido as erro:
        return [Violacao(pasta.name, "R02", str(erro), "bloco.json")]
    obrigatorios = dict.fromkeys([*esquema.obrigatorios, "contratos"])  # sem contrato não há bloco
    detalhes = [f"falta o campo {campo}" for campo in obrigatorios if campo not in descritor]
    if "contratos" in descritor and not _contratos(descritor):
        detalhes.append("contratos não é uma lista com ao menos um contrato")
    valores = [(campo, descritor[campo], aceitos)
               for campo, aceitos in (("forma", esquema.formas), ("estado", esquema.estados))
               if campo in descritor]
    valores += [(f"contratos[{i}].tipo", contrato.get("tipo"), esquema.tipos_de_contrato)
                for i, contrato in enumerate(_contratos(descritor))]
    detalhes += [f"{campo} tem valor não aceito: {valor!r}" for campo, valor, aceitos in valores
                 if valor not in aceitos]
    return [Violacao(pasta.name, "R02", detalhe, "bloco.json") for detalhe in detalhes]


def r03_nome(pasta):
    descritor = _descritor(pasta)
    if descritor is None or descritor.get("nome") == pasta.name:
        return []
    return [Violacao(pasta.name, "R03", f"nome {descritor.get('nome')!r} difere da pasta", "bloco.json")]


def r04_versao(pasta):
    descritor = _descritor(pasta)
    if descritor is None:
        return []
    versao = descritor.get("versao")
    if isinstance(versao, str) and VERSAO_SEMANTICA.fullmatch(versao):
        return []
    return [Violacao(pasta.name, "R04", f"versao não é semântica: {versao!r}", "bloco.json")]


def r05_caminhos(pasta):
    descritor = _descritor(pasta) or {}
    contratos = _contratos(descritor)
    opcionais = [(_objeto(descritor.get("configuracao")).get("esquema"), True),
                 (_objeto(descritor.get("infraestrutura")).get("terraform"), False)]
    citados = [(contrato.get("caminho"), True) for contrato in contratos]
    citados += [citado for citado in opcionais if citado[0] is not None]
    problemas = [_problema_do_caminho(pasta, caminho, deve_ser_json) for caminho, deve_ser_json in citados]
    nomes = [contrato.get("nome") for contrato in contratos]
    problemas += [f"nome de contrato repetido: {nome!r}" for i, nome in enumerate(nomes) if nome in nomes[:i]]
    return [Violacao(pasta.name, "R05", problema) for problema in problemas if problema]


def r06_imports(pasta):
    sem_acesso = []
    violacoes = [violacao for caminho in _percorrer(pasta, sem_acesso.append)
                 if caminho.suffix == ".py" and caminho.is_file()
                 for violacao in _imports_proibidos(pasta, caminho)]
    return violacoes + [_ilegivel(pasta, Path(erro.filename), erro) for erro in sem_acesso]


def r07_terraform(pasta):
    descritor = _descritor(pasta)
    detalhes = []
    if (pasta / "terraform").is_dir():
        detalhes += _problemas_da_excecao(pasta / "terraform/EXCECAO.md")
        if descritor is not None:
            excecao = _objeto(_objeto(descritor.get("portabilidade")).get("excecao"))
            detalhes += [f"portabilidade.excecao sem {campo}" for campo in CAMPOS_DA_EXCECAO
                         if not _preenchido(excecao.get(campo))]
    elif _objeto((descritor or {}).get("infraestrutura")).get("terraform") is not None:
        detalhes.append("infraestrutura.terraform preenchido sem a pasta terraform/")
    return [Violacao(pasta.name, "R07", detalhe) for detalhe in detalhes]


def r08_como_falha(pasta):
    descritor = _descritor(pasta)
    if descritor is None:
        return []
    como_falha = _objeto(descritor.get("como_falha"))
    vazios = [campo for campo in CAMPOS_DE_COMO_FALHA if not _preenchido(como_falha.get(campo))]
    return [Violacao(pasta.name, "R08", f"como_falha sem {campo}", "bloco.json") for campo in vazios]


def r09_nomes_de_arquivo(pasta):
    return [Violacao(pasta.name, "R09", f"nome com acento ou espaço: {_relativo(pasta, caminho)}",
                     _relativo(pasta, caminho))
            for caminho in _percorrer(pasta)
            if not caminho.name.isascii() or re.search(r"\s", caminho.name)]


def r10_usa(pasta):
    usa = (_descritor(pasta) or {}).get("usa", [])
    if not isinstance(usa, list):
        return [Violacao(pasta.name, "R10", "usa não é uma lista", "bloco.json")]
    existentes = [bloco.name for bloco in listar_blocos(pasta.parent)]
    return [Violacao(pasta.name, "R10", f"usa cita bloco inexistente: {nome!r}", "bloco.json")
            for nome in usa if nome not in existentes]


REGRAS = [r01_estrutura, r02_descritor, r03_nome, r04_versao, r05_caminhos,
          r06_imports, r07_terraform, r08_como_falha, r09_nomes_de_arquivo, r10_usa]


def _ler_objeto(caminho):
    try:
        valor = json.loads(caminho.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as erro:
        raise ArquivoInvalido(f"{caminho.name} não pode ser lido como JSON ({type(erro).__name__})") from erro
    if not isinstance(valor, dict):
        raise ArquivoInvalido(f"{caminho.name} não é um objeto JSON")
    return valor


def _ler_esquema(pasta_blocos):
    esquema = _ler_objeto(pasta_blocos / CAMINHO_DO_ESQUEMA)
    try:
        campos = esquema["properties"]
        tipo = campos["contratos"]["items"]["properties"]["tipo"]
        return Esquema(_textos(esquema["required"]), _textos(campos["estado"]["enum"]),
                       _textos(campos["forma"]["enum"]), _textos(tipo["enum"]))
    except (KeyError, TypeError) as erro:
        raise ArquivoInvalido(f"bloco.schema.json não traz as listas que a regra usa ({erro})") from erro


def _textos(valor):
    if not isinstance(valor, list) or not all(isinstance(item, str) for item in valor):
        raise TypeError("era esperada uma lista de textos")
    return valor


def _descritor(pasta):
    """O descritor, ou None se ilegível: quem acusa a leitura é a R02."""
    try:
        return _ler_objeto(pasta / "bloco.json")
    except ArquivoInvalido:
        return None


def _objeto(valor):
    return valor if isinstance(valor, dict) else {}


def _contratos(descritor):
    contratos = descritor.get("contratos")
    return [_objeto(contrato) for contrato in contratos] if isinstance(contratos, list) else []


def _preenchido(valor):
    if isinstance(valor, list):
        return bool(valor) and all(_preenchido(item) for item in valor)
    return isinstance(valor, str) and bool(valor.strip())


def _problemas_da_excecao(caminho):
    if not caminho.is_file():
        return ["falta terraform/EXCECAO.md"]
    try:
        texto = caminho.read_text(encoding="utf-8-sig")
    except (OSError, ValueError) as erro:
        return [f"terraform/EXCECAO.md não pode ser lido ({type(erro).__name__})"]
    return [] if _preenchido(texto) else ["terraform/EXCECAO.md sem conteúdo"]


def _relativo(pasta, caminho):
    return caminho.relative_to(pasta).as_posix()


def _ilegivel(pasta, caminho, erro):
    arquivo = _relativo(pasta, caminho)
    return Violacao(pasta.name, "R06", f"{arquivo} não pode ser lido ({type(erro).__name__})", arquivo)


def _percorrer(pasta, ao_falhar=None):
    """Tudo o que há na pasta. Sem `ao_falhar`, a pasta sem acesso é pulada: quem a acusa é a R06."""
    for atual, pastas, arquivos in os.walk(pasta, onerror=ao_falhar):
        pastas[:] = sorted(p for p in pastas if p not in PASTAS_IGNORADAS)
        yield from (Path(atual, nome) for nome in [*pastas, *sorted(arquivos)])


def _problema_do_caminho(pasta, caminho, deve_ser_json):
    if not _preenchido(caminho) or not isinstance(caminho, str):
        return f"caminho inválido: {caminho!r}"
    try:
        destino = (pasta / caminho).resolve()
        if not destino.is_relative_to(pasta.resolve()):
            return f"caminho fora da pasta do bloco: {caminho!r}"
        if not destino.exists():
            return f"caminho inexistente: {caminho!r}"
        if deve_ser_json:
            json.loads(destino.read_text(encoding="utf-8-sig"))
        elif not destino.is_dir():
            return f"caminho não é uma pasta: {caminho!r}"
    except (OSError, ValueError, RecursionError):
        return f"arquivo não é JSON legível: {caminho!r}"
    return None


def _imports_proibidos(pasta, caminho):
    arquivo = _relativo(pasta, caminho)
    pacote = arquivo.split("/")[:-1]
    permitidos = sys.stdlib_module_names | {pasta.name}
    if pacote[:1] == ["testes"]:
        permitidos |= {"testes"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            arvore = ast.parse(caminho.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, SyntaxError, RecursionError, MemoryError) as erro:
        # MemoryError é como o analisador do Python recusa expressão aninhada demais.
        return [_ilegivel(pasta, caminho, erro)]
    return [Violacao(pasta.name, "R06", f"{arquivo}:{no.lineno} importa {modulo}", arquivo, no.lineno)
            for no in ast.walk(arvore) for modulo in _modulos_proibidos(no, permitidos, len(pacote))]


def _modulos_proibidos(no, permitidos, profundidade):
    if isinstance(no, ast.Import):
        return [nome.name for nome in no.names if nome.name.split(".")[0] not in permitidos]
    if not isinstance(no, ast.ImportFrom):
        return []
    if no.level:
        return ["." * no.level + (no.module or "")] if no.level > profundidade else []
    return [no.module] if no.module.split(".")[0] not in permitidos else []
