"""Núcleo do catálogo: carrega, valida e busca descritores. Não conhece HTTP nem MCP."""

import re
import unicodedata

from catalogo.bloco import PASTA_DE_CONTRATOS, ler_json

CAMPOS_DO_RESUMO = ("nome", "titulo", "versao", "estado", "forma", "proposito")
CAMPOS_DE_BUSCA = ("nome", "titulo", "proposito", "palavras_chave", "quando_usar")
CAMPOS_DO_CONTRATO = ("nome", "tipo", "caminho")
TERMOS_DESCARTADOS = {"para", "com", "que", "uma", "por", "dos", "das", "nos", "nas", "sem"}
TAMANHO_MINIMO_DO_TERMO = 3


class DescritorInvalido(Exception):
    """O descritor não pode ser servido; a mensagem é o motivo."""


class BlocoInexistente(Exception):
    pass


class ContratoIndisponivel(Exception):
    """Contrato não declarado, ausente ou ilegível. Traz os nomes que o bloco declara."""

    def __init__(self, declarados):
        super().__init__("contrato indisponível")
        self.declarados = declarados


class Regras:
    """O que o esquema do descritor exige, lido do arquivo de contrato."""

    def __init__(self, esquema):
        propriedades = esquema["properties"]
        self.obrigatorios = esquema["required"]
        self.formas = propriedades["forma"]["enum"]
        self.estados = propriedades["estado"]["enum"]
        self.tipos = propriedades["contratos"]["items"]["properties"]["tipo"]["enum"]

    def conferir(self, descritor, pasta):
        if not isinstance(descritor, dict):
            raise DescritorInvalido("o descritor não é um objeto JSON")
        ausentes = [campo for campo in self.obrigatorios if campo not in descritor]
        if ausentes:
            raise DescritorInvalido("campo obrigatório ausente: " + ", ".join(ausentes))
        if descritor["nome"] != pasta.name:
            raise DescritorInvalido("nome diferente do nome da pasta")
        if descritor["forma"] not in self.formas:
            raise DescritorInvalido("forma fora da lista aceita")
        if descritor["estado"] not in self.estados:
            raise DescritorInvalido("estado fora da lista aceita")
        self._conferir_contratos(descritor["contratos"], pasta)

    def _conferir_contratos(self, contratos, pasta):
        if not isinstance(contratos, list):
            raise DescritorInvalido("contratos não é uma lista")
        nomes = []
        for contrato in contratos:
            if not isinstance(contrato, dict) or any(campo not in contrato for campo in CAMPOS_DO_CONTRATO):
                raise DescritorInvalido("item de contratos sem nome, tipo ou caminho")
            if not isinstance(contrato["nome"], str):
                raise DescritorInvalido("nome de contrato não é texto")
            if contrato["tipo"] not in self.tipos:
                raise DescritorInvalido("tipo de contrato fora da lista aceita")
            if contrato["nome"] in nomes:
                raise DescritorInvalido("nome de contrato repetido")
            if not _fica_dentro(pasta, contrato["caminho"]):
                raise DescritorInvalido("caminho de contrato fora da pasta do bloco")
            nomes.append(contrato["nome"])


class Catalogo:
    def __init__(self, formas):
        self.formas = formas
        self.recusados = []
        self._descritores = {}
        self._pastas = {}

    def __len__(self):
        return len(self._descritores)

    def aceitar(self, descritor, pasta):
        nome = descritor["nome"]
        if nome in self._descritores:
            raise DescritorInvalido("nome repetido: já existe um bloco aceito com ele")
        self._descritores[nome] = descritor
        self._pastas[nome] = pasta

    def recusar(self, arquivo, motivo):
        self.recusados.append({"arquivo": str(arquivo), "motivo": motivo})

    def buscar(self, texto="", forma=None):
        """Resumos dos blocos, do que casa com mais termos para o que casa com menos."""
        termos = _termos(texto)
        achados = []
        for nome, descritor in self._descritores.items():
            if forma is not None and descritor["forma"] != forma:
                continue
            texto_do_bloco = _texto_de_busca(descritor)
            casados = sum(termo in texto_do_bloco for termo in termos)
            if casados or not termos:
                achados.append((-casados, nome))
        return [{campo: self._descritores[nome][campo] for campo in CAMPOS_DO_RESUMO}
                for _, nome in sorted(achados)]

    def descrever(self, nome):
        if nome not in self._descritores:
            raise BlocoInexistente(nome)
        return self._descritores[nome]

    def contrato(self, nome, nome_do_contrato):
        caminhos = {contrato["nome"]: contrato["caminho"] for contrato in self.descrever(nome)["contratos"]}
        try:
            conteudo = ler_json(self._pastas[nome] / caminhos[nome_do_contrato])
        except (KeyError, OSError, ValueError) as erro:
            raise ContratoIndisponivel(list(caminhos)) from erro
        if not isinstance(conteudo, dict):
            raise ContratoIndisponivel(list(caminhos))
        return conteudo


def carregar(raizes):
    """Lê os descritores de todas as raízes. O que falha é recusado sozinho."""
    regras = Regras(ler_json(PASTA_DE_CONTRATOS / "bloco.schema.json"))
    catalogo = Catalogo(regras.formas)
    for raiz in raizes:
        try:
            arquivos = sorted(pasta / "bloco.json" for pasta in raiz.iterdir())
        except OSError:
            catalogo.recusar(raiz, "raiz ilegível")
            continue
        for arquivo in filter(_existe, arquivos):
            _carregar_descritor(catalogo, regras, arquivo)
    return catalogo


def _carregar_descritor(catalogo, regras, arquivo):
    try:
        descritor = ler_json(arquivo)
        regras.conferir(descritor, arquivo.parent)
        catalogo.aceitar(descritor, arquivo.parent)
    except DescritorInvalido as erro:
        catalogo.recusar(arquivo, str(erro))
    except OSError:
        catalogo.recusar(arquivo, "arquivo ilegível")
    except ValueError:
        catalogo.recusar(arquivo, "não é JSON em UTF-8, ou traz número fora do formato")


def _existe(arquivo):
    try:
        return arquivo.exists()
    except OSError:
        return True  # a leitura falha em seguida e o arquivo aparece entre os recusados


def _fica_dentro(pasta, caminho):
    try:
        return (pasta / caminho).resolve().is_relative_to(pasta.resolve())
    except (OSError, TypeError, ValueError):
        return False


def _normalizar(texto):
    decomposto = unicodedata.normalize("NFD", texto.lower())
    return "".join(letra for letra in decomposto if not unicodedata.combining(letra))


def _termos(texto):
    palavras = re.findall(r"[^\W_]+", _normalizar(texto))
    return {palavra for palavra in palavras
            if len(palavra) >= TAMANHO_MINIMO_DO_TERMO and palavra not in TERMOS_DESCARTADOS}


def _texto_de_busca(descritor):
    partes = []
    for campo in CAMPOS_DE_BUSCA:
        valor = descritor.get(campo)
        partes.extend(valor if isinstance(valor, list) else [valor])
    return _normalizar(" ".join(parte for parte in partes if isinstance(parte, str)))
