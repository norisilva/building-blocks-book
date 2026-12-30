"""O laço: lê, projeta, publica em todos os destinos e só então confirma."""

from distribuidor.projecao import ErroDeProjecao, projetar
from distribuidor.transporte import FalhaDoTransporte

RECUSADO_PELO_CONTEUDO = (400, 413)


class SemAssinante(Exception):
    """Falha temporária: ninguém receberia a cópia publicada."""


class Ciclo:
    def __init__(self, config, transporte, saude, registrar, relogio, sortear_hex, dormir):
        self._config = config
        self._transporte = transporte
        self._saude = saude
        self._registrar = registrar
        self._relogio = relogio
        self._sortear_hex = sortear_hex
        self._dormir = dormir
        self._intervalo = config["pausa"]["inicial_segundos"]
        self._assinado = False
        self._uma_por_vez = False

    def executar(self):
        while True:
            self.passo()

    def passo(self):
        try:
            if not self._assinado:
                self._assinar()
            maximo = 1 if self._uma_por_vez else self._config["leitura"]["max"]
            mensagens = self._transporte.ler(maximo,
                                             self._config["leitura"]["espera_segundos"])
        except FalhaDoTransporte as falha:
            # 404 na leitura: a assinatura sumiu e precisa ser criada de novo.
            self._assinado = self._assinado and falha.status != 404
            self._pausar(falha)
            return
        self._saude.transporte_respondeu()
        if not mensagens:
            self._saude.normalizar()
        self._saude.somar("lidos", len(mensagens))
        self._tratar_lote(mensagens)

    def _assinar(self):
        limites = self._config["transporte"]
        self._transporte.assinar(limites["max_entregas"], limites["visibilidade_segundos"])
        self._assinado = True
        self._saude.ficar_pronto()
        self._saude.normalizar()
        self._registrar("info", "assinatura criada", topico=self._config["origem"]["topico"])

    def _tratar_lote(self, mensagens):
        for posicao, (recibo, evento) in enumerate(mensagens):
            try:
                self._tratar(recibo, evento)
            except (FalhaDoTransporte, SemAssinante) as falha:
                self._devolver([recibo for recibo, _ in mensagens[posicao:]])
                self._pausar(falha, **_referencia(evento))
                return

    def _tratar(self, recibo, evento):
        try:
            projecoes = projetar(evento, self._config, self._relogio(), self._sortear_hex)
            for destino, derivado in projecoes:
                self._publicar(destino, derivado)
        except ErroDeProjecao as erro:
            self._descartar(recibo, evento, str(erro))
            return
        if not self._transporte.confirmar(recibo):
            self._registrar("aviso", "recibo vencido na confirmacao", **_referencia(evento))
            return
        self._saude.somar("confirmados")
        if not projecoes:
            self._saude.somar("sem_destino")
        self._intervalo = self._config["pausa"]["inicial_segundos"]
        self._uma_por_vez = False
        self._saude.normalizar()

    def _descartar(self, recibo, evento, motivo):
        rejeitados = self._transporte.rejeitar_em_definitivo(recibo, motivo)
        self._saude.somar("definitivos", rejeitados)
        self._saude.normalizar()
        if not rejeitados:
            self._registrar("aviso", "recibo vencido na rejeicao definitiva", motivo=motivo,
                            **_referencia(evento))
            return
        self._registrar("erro", "mensagem rejeitada em definitivo", motivo=motivo,
                        **_referencia(evento))

    def _publicar(self, destino, derivado):
        try:
            assinaturas = self._transporte.publicar(destino["topico"], derivado)
        except FalhaDoTransporte as falha:
            if falha.status in RECUSADO_PELO_CONTEUDO:
                # O mesmo evento seria recusado de novo: repetir só gastaria entregas.
                raise ErroDeProjecao(f"destino {destino['nome']}: {falha}") from None
            raise
        if assinaturas == 0:
            self._saude.somar("sem_assinante")
            self._registrar("aviso", "publicacao sem assinante", topico=destino["topico"],
                            **_referencia(derivado))
            if destino["sem_assinante"] == "recusar":
                raise SemAssinante(f"destino {destino['nome']} sem assinante")
        self._saude.somar("publicados")

    def _devolver(self, recibos):
        try:
            self._saude.somar("rejeitados", self._transporte.rejeitar(recibos, self._intervalo))
        except FalhaDoTransporte as falha:
            self._registrar("aviso", "rejeicao falhou; o prazo de visibilidade devolve",
                            motivo=str(falha))

    def _pausar(self, falha, **referencia):
        # Até uma confirmação, a mensagem que falha não leva outras do lote com ela.
        self._uma_por_vez = True
        self._saude.degradar(transporte_falhou=isinstance(falha, FalhaDoTransporte))
        self._registrar("aviso", "em pausa", motivo=str(falha), segundos=self._intervalo,
                        **referencia)
        self._dormir(self._intervalo)
        self._intervalo = min(self._intervalo * 2, self._config["pausa"]["maxima_segundos"])


def _referencia(evento):
    """Só os identificadores do evento podem ir para o log."""
    if not isinstance(evento, dict):
        return {}
    campos = {"evento_id": evento.get("id"), "correlacao": evento.get("correlacao")}
    return {nome: valor for nome, valor in campos.items() if isinstance(valor, str)}
