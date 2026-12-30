"""Lê, trata e confirma cada mensagem, e pausa quando uma dependência falha."""
import time
from datetime import datetime, timezone

from ingestao import carimbo
from ingestao.chaves import Chaves, ChavesIndisponiveis, ErroDeChaves, PedidoRecusado, Situacao
from ingestao.destino import Destino, DestinoIndisponivel, EventoRecusado, saudavel
from ingestao.mapa import ErroDeMapa
from ingestao.registro import registrar
from ingestao.transporte import AssinaturaInexistente, ErroDeTransporte, Transporte

SEM_ASSINANTE = "saida sem assinante"
CHAVE_RECUSADA = "pedido recusado pela idempotencia"
INESPERADA = "falha inesperada"
SEM_DEPENDENCIA_FORA = (SEM_ASSINANTE, CHAVE_RECUSADA, INESPERADA)


class FalhaTemporaria(Exception):
    def __init__(self, dependencia, detalhe):
        super().__init__(f"{dependencia}: {detalhe}")
        self.dependencia = dependencia


class Ciclo:
    def __init__(self, config, estado, esperar=time.sleep):
        self._config = config
        self._estado = estado
        self._esperar = esperar
        self._assinatura = config["assinatura"]
        self._transporte = Transporte(config["transporte"]["url"], self._assinatura)
        destino, chaves = config["destino"], config["idempotencia"]
        self._destino = Destino(destino["url"], destino["tempo_limite_segundos"])
        self._sondas = {"destino": (destino["saude_url"], destino["tempo_limite_segundos"])}
        self._chaves = None
        if chaves:
            prazo = chaves["tempo_limite_segundos"]
            self._chaves = Chaves(chaves["url"], chaves["reserva_segundos"], chaves["validade_segundos"], prazo)
            self._sondas["idempotencia"] = (chaves["url"] + "/saude", prazo)
        self._intervalo = config["pausa"]["inicial_segundos"]
        self._topicos_de_uma_em_uma = set()

    def executar(self):
        while not self._terminou_bem(self.preparar):
            pass
        while True:
            self._terminou_bem(self.volta)

    def _terminou_bem(self, passo):
        """Exceção inesperada vira log e espera: o ciclo não pode morrer com o /saude de pé."""
        try:
            passo()
        except Exception as erro:
            registrar("erro", "falha inesperada no ciclo", tipo=type(erro).__name__)
            self._esperar(self._proximo_intervalo())
            return False
        return True

    def preparar(self):
        """Cria as assinaturas; insiste até o transporte responder."""
        while True:
            try:
                for entrada in self._config["entradas"]:
                    self._assinar(entrada["topico"])
                break
            except ErroDeTransporte as erro:
                self._estado.dependencia("transporte", False)
                registrar("aviso", "assinatura não criada", detalhe=str(erro))
                self._esperar(self._proximo_intervalo())
        self._estado.dependencia("transporte", True)
        self._estado.ficar_pronto()

    def _assinar(self, topico):
        parametros = self._config["transporte"]
        self._transporte.assinar(topico, parametros["max_entregas"], parametros["visibilidade_segundos"])

    def volta(self):
        """Lê cada entrada uma vez; dorme se todas vieram vazias."""
        try:
            leu = [self._atender(entrada) for entrada in self._config["entradas"]]
        except FalhaTemporaria as falha:
            self._pausar(falha)
            return
        if not any(leu):
            self._esperar(self._config["leitura"]["espera_segundos"])

    def _atender(self, entrada):
        """Depois de uma falha, o tópico é lido de uma em uma até confirmar uma mensagem dele."""
        try:
            return self._ler_e_tratar(entrada)
        except Exception:
            self._topicos_de_uma_em_uma.add(entrada["topico"])
            raise

    def _ler_e_tratar(self, entrada):
        topico = entrada["topico"]
        lido_em = time.monotonic()
        try:
            lote = self._ler(topico)
        except ErroDeTransporte as erro:
            raise FalhaTemporaria("transporte", erro) from erro
        recebido_em = datetime.now(timezone.utc)
        self._estado.dependencia("transporte", True)
        self._estado.contar("lidos", len(lote))
        for posicao, mensagem in enumerate(lote):
            if posicao and not self._cabe_na_visibilidade(lido_em):
                registrar("aviso", "lote lento: o resto foi devolvido", topico=topico, devolvidas=len(lote) - posicao)
                self._devolver(topico, [m["recibo"] for m in lote[posicao:]], 0, "sem tempo na visibilidade")
                break
            try:
                self._tratar(entrada, mensagem, recebido_em)
            except FalhaTemporaria:
                self._devolver(topico, [m["recibo"] for m in lote[posicao + 1:]], self._intervalo)
                raise
        return bool(lote)

    def _ler(self, topico):
        maximo = 1 if topico in self._topicos_de_uma_em_uma else self._config["leitura"]["max"]
        try:
            return self._transporte.ler(topico, maximo)
        except AssinaturaInexistente:
            registrar("aviso", "assinatura recriada", topico=topico)
            self._assinar(topico)
            return self._transporte.ler(topico, maximo)

    def _cabe_na_visibilidade(self, lido_em):
        """Diz se outra entrega ao produto, no pior caso, termina antes de a mensagem reaparecer."""
        gasto = time.monotonic() - lido_em
        return gasto + self._config["destino"]["tempo_limite_segundos"] < self._config["transporte"]["visibilidade_segundos"]

    def _tratar(self, entrada, mensagem, recebido_em):
        topico, recibo, evento = entrada["topico"], mensagem["recibo"], None
        try:
            evento = carimbo.canonico(mensagem["evento"], mensagem["entregas"], entrada, self._assinatura,
                                      recebido_em, datetime.now(timezone.utc))
            reserva = self._reservar(evento)
            if reserva and reserva.situacao is Situacao.CONCLUIDA:
                self._estado.contar("duplicados")
            elif reserva and reserva.situacao is Situacao.EM_ANDAMENTO:
                self._devolver(topico, [recibo], reserva.esperar_segundos)
                return
            else:
                self._processar(evento, reserva)
        except ErroDeMapa as erro:
            self._rejeitar_em_definitivo(topico, recibo, str(erro))
            return
        except EventoRecusado:
            self._rejeitar_em_definitivo(topico, recibo, "recusada pelo destino", evento)
            return
        except Exception as erro:
            prevista = isinstance(erro, FalhaTemporaria)
            falha = erro if prevista else FalhaTemporaria(INESPERADA, type(erro).__name__)
            registrar("aviso" if prevista else "erro", "falha temporária", evento, topico=topico, detalhe=str(falha))
            self._devolver(topico, [recibo], self._intervalo)
            raise falha
        self._confirmar(topico, recibo, evento)

    def _reservar(self, evento):
        """Devolve a reserva, ou None quando segue sem verificação."""
        if not self._chaves:
            return None
        try:
            reserva = self._chaves.reservar(self._chave(evento))
        except PedidoRecusado as erro:
            raise FalhaTemporaria(CHAVE_RECUSADA, erro) from erro
        except ChavesIndisponiveis as erro:
            if self._config["idempotencia"]["se_indisponivel"] == "recusar":
                raise FalhaTemporaria("idempotencia", erro) from erro
            self._estado.dependencia("idempotencia", False)
            registrar("aviso", "seguindo sem verificar duplicidade", evento, detalhe=str(erro))
            evento["duplicidadeverificada"] = False
            return None
        self._estado.dependencia("idempotencia", True)
        return reserva

    def _processar(self, evento, reserva):
        """Entrega e publica. A chave termina concluída, ou liberada se algo falha."""
        try:
            resposta = self._entregar(evento)
            if resposta is not None:
                self._publicar(evento, resposta)
        except Exception:
            self._encerrar_chave("liberar", evento, reserva)
            raise
        self._encerrar_chave("concluir", evento, reserva)

    def _entregar(self, evento):
        try:
            resposta = self._destino.entregar(evento)
        except DestinoIndisponivel as erro:
            raise FalhaTemporaria("destino", erro) from erro
        self._estado.contar("entregues")
        return resposta

    def _publicar(self, evento, resposta):
        saida = self._config["saida"]
        derivado = carimbo.saida(evento, resposta, saida["tipo"], self._assinatura, datetime.now(timezone.utc))
        try:
            assinaturas = self._transporte.publicar(saida["topico"], derivado)
        except ErroDeTransporte as erro:
            raise FalhaTemporaria("transporte", erro) from erro
        if assinaturas == 0:
            self._estado.contar("sem_assinante")
            registrar("aviso", "publicacao sem assinante", evento, topico=saida["topico"])
            if saida["sem_assinante"] == "recusar":
                raise FalhaTemporaria(SEM_ASSINANTE, saida["topico"])
        self._estado.contar("publicados")

    def _chave(self, evento):
        return f"{self._assinatura}:{evento['id']}"

    def _encerrar_chave(self, operacao, evento, reserva):
        if not reserva:
            return
        try:
            getattr(self._chaves, operacao)(self._chave(evento), reserva.dono)
        except ErroDeChaves as erro:
            registrar("aviso", f"falha ao {operacao} a chave", evento, detalhe=str(erro))

    def _confirmar(self, topico, recibo, evento):
        try:
            valia = self._transporte.confirmar(topico, recibo)
        except ErroDeTransporte as erro:
            raise FalhaTemporaria("transporte", erro) from erro
        if not valia:
            registrar("aviso", "recibo vencido na confirmação", evento)
            return
        self._estado.contar("confirmados")
        self._topicos_de_uma_em_uma.discard(topico)
        self._intervalo = self._config["pausa"]["inicial_segundos"]

    def _rejeitar_em_definitivo(self, topico, recibo, motivo, evento=None):
        registrar("erro", "mensagem rejeitada em definitivo", evento, motivo=motivo, topico=topico)
        try:
            self._transporte.rejeitar(topico, [recibo], motivo, definitivo=True)
        except ErroDeTransporte as erro:
            raise FalhaTemporaria("transporte", erro) from erro
        self._estado.contar("definitivos")

    def _devolver(self, topico, recibos, atraso, motivo="falha temporária"):
        """Se a rejeição falha, a mensagem volta pelo prazo de visibilidade."""
        if not recibos:
            return
        try:
            self._transporte.rejeitar(topico, recibos, motivo, atraso)
            self._estado.contar("rejeitados", len(recibos))
        except ErroDeTransporte as erro:
            registrar("aviso", "rejeição não aceita pelo transporte", detalhe=str(erro))

    def _pausar(self, falha):
        dependencia = falha.dependencia
        if dependencia not in SEM_DEPENDENCIA_FORA:
            self._estado.dependencia(dependencia, False)
        self._estado.pausar(True)
        registrar("aviso", "em pausa", detalhe=str(falha), segundos=self._intervalo)
        self._esperar(self._proximo_intervalo())
        if dependencia in self._sondas:
            while not saudavel(*self._sondas[dependencia]):
                self._esperar(self._proximo_intervalo())
            self._estado.dependencia(dependencia, True)
        self._estado.pausar(False)

    def _proximo_intervalo(self):
        """Devolve o intervalo atual e dobra o seguinte, até o máximo."""
        atual = self._intervalo
        self._intervalo = min(atual * 2, self._config["pausa"]["maxima_segundos"])
        return atual
