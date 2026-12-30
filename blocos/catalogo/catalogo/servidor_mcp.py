"""Servidor MCP sobre stdio: o laço de linhas e o despacho dos métodos, sobre o núcleo."""

import json

from catalogo.bloco import NOME, PASTA_DE_CONTRATOS, interpretar_json, ler_json, versao
from catalogo.descritores import BlocoInexistente, ContratoIndisponivel

JSON_INVALIDO, PEDIDO_INVALIDO, METODO_INEXISTENTE = -32700, -32600, -32601
PARAMETROS_INVALIDOS, VERSAO_NAO_ATENDIDA = -32602, -32022

PREFIXO = "io.modelcontextprotocol/"
CACHE = {"ttlMs": 300_000, "cacheScope": "public"}


class ErroDeProtocolo(Exception):
    def __init__(self, codigo, mensagem, dados=None):
        super().__init__(mensagem)
        self.erro = {"code": codigo, "message": mensagem}
        if dados is not None:
            self.erro["data"] = dados


class ErroDeFerramenta(Exception):
    """Falha de execução: vira resultado com isError, para o agente ler e corrigir."""


class ServidorMcp:
    def __init__(self, catalogo):
        contrato = ler_json(PASTA_DE_CONTRATOS / "mcp.json")
        self._catalogo = catalogo
        self._instrucoes = contrato["instrucoes"]
        self._capacidades = contrato["capacidades"]
        self._ferramentas = contrato["tools"]
        self._legada = contrato["revisao_legada_aceita"]
        self._versoes = [contrato["revisao"], self._legada]
        self._identidade = {"name": NOME, "version": versao()}
        self._aberto_por_initialize = False
        self._metodos = {
            "server/discover": self._descobrir,
            "tools/list": self._listar,
            "tools/call": self._chamar,
        }

    def servir(self, entrada, saida):
        """Atende uma mensagem por linha até a entrada fechar. Os canos são binários."""
        for linha in entrada:
            resposta = self.responder(linha)
            if resposta is not None:
                # ASCII com escapes: UTF-8 válido para qualquer texto e sem quebra de linha.
                saida.write(json.dumps(resposta).encode("ascii") + b"\n")
                saida.flush()

    def responder(self, linha):
        try:
            mensagem = interpretar_json(linha.decode("utf-8"))
        except ValueError:
            return _erro(ErroDeProtocolo(JSON_INVALIDO, "A linha não é JSON em UTF-8"))
        if not isinstance(mensagem, dict) or not isinstance(mensagem.get("method"), str):
            return _erro(ErroDeProtocolo(PEDIDO_INVALIDO, "A mensagem não é um pedido JSON-RPC 2.0"))
        if "id" not in mensagem:
            return None
        cabecalho = {"id": mensagem["id"]}
        try:
            resultado = self._atender(mensagem["method"], mensagem.get("params", {}))
        except ErroDeProtocolo as erro:
            return _erro(erro, cabecalho)
        return {"jsonrpc": "2.0", **cabecalho, "result": resultado}

    def _atender(self, metodo, parametros):
        if not isinstance(parametros, dict):
            raise ErroDeProtocolo(PARAMETROS_INVALIDOS, "params precisa ser um objeto")
        if metodo == "initialize":
            return self._abrir()
        if metodo == "ping" and self._aberto_por_initialize:
            return {}
        if metodo not in self._metodos:
            raise ErroDeProtocolo(METODO_INEXISTENTE, "Método inexistente")
        if self._aberto_por_initialize and "_meta" not in parametros:
            return self._metodos[metodo](parametros)
        self._conferir_meta(parametros.get("_meta"))
        return {**self._metodos[metodo](parametros), "resultType": "complete",
                "_meta": {PREFIXO + "serverInfo": self._identidade}}

    def _conferir_meta(self, meta):
        for campo in ("protocolVersion", "clientCapabilities"):
            if not isinstance(meta, dict) or PREFIXO + campo not in meta:
                raise ErroDeProtocolo(PARAMETROS_INVALIDOS, f"Falta {PREFIXO}{campo} em params._meta")
        pedida = meta[PREFIXO + "protocolVersion"]
        if pedida not in self._versoes:
            raise ErroDeProtocolo(VERSAO_NAO_ATENDIDA, "Versão de protocolo não atendida",
                                  {"supported": self._versoes, "requested": pedida})

    def _abrir(self):
        self._aberto_por_initialize = True
        return {"protocolVersion": self._legada, "capabilities": self._capacidades,
                "serverInfo": self._identidade, "instructions": self._instrucoes}

    def _descobrir(self, _parametros):
        return {"supportedVersions": self._versoes, "capabilities": self._capacidades,
                "instructions": self._instrucoes, **CACHE}

    def _listar(self, _parametros):
        return {"tools": self._ferramentas, **CACHE}

    def _chamar(self, parametros):
        nome = parametros.get("name")
        ferramenta = next((item for item in self._ferramentas if item["name"] == nome), None)
        if ferramenta is None:
            raise ErroDeProtocolo(PARAMETROS_INVALIDOS, "Ferramenta desconhecida")
        argumentos = parametros.get("arguments", {})
        try:
            _conferir_argumentos(argumentos, ferramenta["inputSchema"])
            conteudo = self._executar(nome, argumentos)
        except ErroDeFerramenta as erro:
            return {"content": [{"type": "text", "text": str(erro)}], "isError": True}
        texto = json.dumps(conteudo, ensure_ascii=False)
        return {"content": [{"type": "text", "text": texto}], "structuredContent": conteudo, "isError": False}

    def _executar(self, ferramenta, argumentos):
        try:
            match ferramenta:
                case "buscar_blocos":
                    return {"blocos": self._catalogo.buscar(argumentos.get("texto", ""), argumentos.get("forma"))}
                case "descrever_bloco":
                    return self._catalogo.descrever(argumentos["nome"])
                case "obter_contrato":
                    return self._catalogo.contrato(argumentos["nome"], argumentos["contrato"])
        except BlocoInexistente:
            raise ErroDeFerramenta("Bloco não encontrado. Use buscar_blocos para ver os nomes.") from None
        except ContratoIndisponivel as erro:
            declarados = ", ".join(map(str, erro.declarados))
            raise ErroDeFerramenta("Contrato não declarado ou ilegível. "
                                   f"Contratos que o bloco declara: {declarados}.") from None
        raise ErroDeProtocolo(PARAMETROS_INVALIDOS, "Ferramenta desconhecida")


def _conferir_argumentos(argumentos, esquema):
    """Aplica o que os inputSchema do contrato usam: campos, obrigatórios, texto e lista de valores."""
    if not isinstance(argumentos, dict):
        raise ErroDeFerramenta("arguments precisa ser um objeto.")
    propriedades = esquema["properties"]
    if any(campo not in propriedades for campo in argumentos):
        raise ErroDeFerramenta("Argumento desconhecido. Aceitos: " + ", ".join(propriedades) + ".")
    for campo in esquema.get("required", []):
        if campo not in argumentos:
            raise ErroDeFerramenta(f"Falta o argumento obrigatório {campo}.")
    for campo, valor in argumentos.items():
        aceitos = propriedades[campo].get("enum")
        if aceitos and valor not in aceitos:
            raise ErroDeFerramenta(f"Valor inválido em {campo}. Aceitos: " + ", ".join(aceitos) + ".")
        if not isinstance(valor, str):
            raise ErroDeFerramenta(f"O argumento {campo} precisa ser texto.")


def _erro(erro, cabecalho=None):
    return {"jsonrpc": "2.0", **(cabecalho or {}), "error": erro.erro}
