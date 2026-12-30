"""Laço do bloco: lê, publica um pedido por canal, confirma, rejeita e pausa."""

import json

from .modelos import ErroPreenchimento
from .pedido import montar_pedidos
from .registro import registrar
from .regras import escolher_regra
from .transporte import ErroTransporte

CONTADORES = ("lidos", "confirmados", "publicados", "sem_regra", "sem_destinatario",
              "rejeitados", "definitivos", "sem_assinante")
RECUSADO_PELO_CONTEUDO = (400, 413)


class FalhaTemporaria(Exception):
    """O efeito não foi concluído, mas a mesma mensagem pode passar depois."""


class ErroDefinitivo(Exception):
    """A mensagem nunca vai passar, com qualquer número de tentativas."""


def _rastreio(evento):
    campos = {"evento_id": evento.get("id"), "correlacao": evento.get("correlacao")}
    return {nome: valor for nome, valor in campos.items() if isinstance(valor, str)}


class Ciclo:
    def __init__(self, config, modelos, transporte, esperar):
        self._config = config
        self._modelos = modelos
        self._transporte = transporte
        self._esperar = esperar
        self._intervalo = config["pausa"]["inicial_segundos"]
        self._contadores = dict.fromkeys(CONTADORES, 0)
        self._assinado = False
        self._pronto = False
        self._uma_por_vez = False  # de uma falha temporária até a próxima confirmação
        self._falha = None  # None, "leitura" ou "tratamento"
        self._transporte_falhou = False

    def situacao(self):
        return {
            "estado": "ok" if self._pronto and not self._falha else "degradado",
            "pronto": self._pronto,
            "dependencias": {"transporte": "indisponivel" if self._transporte_falhou else "ok"},
            "modelos": {nome: modelo.versao for nome, modelo in self._modelos.items()},
            "contadores": dict(self._contadores),
        }

    def passo(self):
        """Uma leitura e o tratamento do lote, ou uma pausa se algo falhou."""
        try:
            self._garantir_assinatura()
            mensagens = self._transporte.ler(self._uma_por_vez)
        except ErroTransporte as erro:
            self._assinado = self._assinado and erro.status != 404
            self._pausar("leitura", erro)
            return
        self._transporte_falhou = False
        if self._falha == "leitura":
            self._falha = None
        self._contadores["lidos"] += len(mensagens)
        for indice, mensagem in enumerate(mensagens):
            try:
                self._tratar(mensagem)
            except (FalhaTemporaria, ErroTransporte) as erro:
                self._uma_por_vez = True
                self._devolver(mensagens[indice:])
                self._pausar("tratamento", erro)
                return

    def _garantir_assinatura(self):
        if not self._assinado:
            self._transporte.assinar()
            self._assinado = self._pronto = True

    def _tratar(self, mensagem):
        recibo, evento = mensagem["recibo"], mensagem["evento"]
        try:
            for pedido in self._montar(evento):
                self._publicar(pedido)
        except (ErroPreenchimento, ErroDefinitivo) as erro:
            if not self._transporte.rejeitar([recibo], str(erro), definitivo=True):
                registrar("aviso", "recibo vencido ao rejeitar", **_rastreio(evento))
                return
            self._contadores["definitivos"] += 1
            registrar("erro", f"rejeicao definitiva: {erro}", **_rastreio(evento))
            return
        self._confirmar(recibo, evento)

    def _montar(self, evento):
        regra = escolher_regra(self._config["regras"], evento)
        if regra is None:
            self._contadores["sem_regra"] += 1
            return []
        try:
            pedidos = montar_pedidos(self._config, self._modelos, regra, evento)
            json.dumps(pedidos, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            raise ErroDefinitivo("evento com texto que nao cabe em UTF-8") from None
        if not pedidos:
            self._contadores["sem_destinatario"] += 1
        return pedidos

    def _publicar(self, pedido):
        try:
            assinaturas = self._transporte.publicar(pedido)
        except ErroTransporte as erro:
            if erro.status in RECUSADO_PELO_CONTEUDO:
                raise ErroDefinitivo(f"pedido recusado pelo transporte, {erro}") from erro
            raise
        if assinaturas == 0:
            saida = self._config["saida"]
            self._contadores["sem_assinante"] += 1
            registrar("aviso", "publicacao sem assinante", topico=saida["topico"])
            if saida["sem_assinante"] == "recusar":
                raise FalhaTemporaria("publicacao sem assinante")
        self._contadores["publicados"] += 1

    def _confirmar(self, recibo, evento):
        if not self._transporte.confirmar(recibo):
            registrar("aviso", "recibo vencido ao confirmar", **_rastreio(evento))
            return
        self._contadores["confirmados"] += 1
        self._intervalo = self._config["pausa"]["inicial_segundos"]
        self._falha = None
        self._uma_por_vez = False

    def _devolver(self, mensagens):
        try:
            recibos = [mensagem["recibo"] for mensagem in mensagens]
            self._contadores["rejeitados"] += self._transporte.rejeitar(recibos, "falha temporaria", self._intervalo)
        except ErroTransporte as erro:
            self._transporte_falhou = True
            registrar("aviso", f"mensagens voltam pelo prazo de visibilidade: {erro}")

    def _pausar(self, falha, erro):
        if isinstance(erro, ErroTransporte):
            self._transporte_falhou = True
        self._falha = falha
        registrar("aviso", f"em pausa: {erro}", segundos=self._intervalo)
        self._esperar(self._intervalo)
        self._intervalo = min(self._intervalo * 2, self._config["pausa"]["maxima_segundos"])
