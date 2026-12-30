"""O modelo do contrato sobre um tópico e duas filas por assinatura: a de trabalho e a de mortas."""
import hashlib
import json
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from dataclasses import dataclass

from botocore.exceptions import BotoCoreError, ClientError

from .registro import instante, registrar

RETENCAO_MAXIMA = str(14 * 24 * 3600)
LOTE = 10  # máximo do provedor por leitura
VISIBILIDADE_DA_LISTAGEM = 60
LIMITE_DE_ENTREGAS = "limite de entregas"
FILA_INEXISTENTE = ("QueueDoesNotExist", "AWS.SimpleQueueService.NonExistentQueue")
RECIBO_VENCIDO = ("ReceiptHandleIsInvalid", "InvalidParameterValue", "MessageNotInflight",
                  "AWS.SimpleQueueService.MessageNotInflight")
FORA_DO_PROVEDOR = {0xFFFE: "\\ufffe", 0xFFFF: "\\uffff"}  # em JSON, o escape tem o mesmo valor


class NaoEncontrado(Exception):
    pass


class Indisponivel(Exception):
    pass


@dataclass(frozen=True)
class Fila:
    url: str
    url_das_mortas: str
    max_entregas: int
    visibilidade: int


@dataclass(frozen=True)
class Entrega:
    fila: Fila
    mensagem: dict
    vence: float


def codigo_de(falha):
    return falha.response.get("Error", {}).get("Code", "")


@contextmanager
def provedor():
    """Traduz a falha do provedor para as duas que o contrato conhece."""
    try:
        yield
    except ClientError as falha:
        if codigo_de(falha) in FILA_INEXISTENTE:
            raise NaoEncontrado from None
        raise Indisponivel(codigo_de(falha)) from None
    except BotoCoreError as falha:
        raise Indisponivel(type(falha).__name__) from None


def atributo(mensagem, nome, padrao):
    return mensagem.get("MessageAttributes", {}).get(nome, {}).get("StringValue", padrao)


def atributos(**valores):
    return {nome: {"DataType": "String", "StringValue": str(valor)} for nome, valor in valores.items()}


def entregas_de(mensagem):
    return int(mensagem["Attributes"]["ApproximateReceiveCount"])


class Filas:
    def __init__(self, sns, sqs, prefixo):
        self._sns, self._sqs, self._prefixo = sns, sqs, prefixo
        self._conhecidas = {}
        self._entregas = {}
        self._ultima_posicao = 0
        self._trava = threading.Lock()
        self._trava_das_mortas = threading.Lock()
        self._trava_das_assinaturas = threading.Lock()

    def _nome(self, *partes):
        """Nome curto e sem ponto; o nome do contrato fica nas etiquetas do recurso."""
        return f"{self._prefixo}-{hashlib.sha256('/'.join(partes).encode()).hexdigest()[:32]}"

    def _proxima_posicao(self):
        with self._trava:
            self._ultima_posicao = max(self._ultima_posicao + 1, time.time_ns() // 1000)
            return self._ultima_posicao

    def publicar(self, topico, texto):
        with provedor():
            arn = self._sns.create_topic(Name=self._nome(topico))["TopicArn"]
            # contar antes: uma assinatura criada no meio gera repetição, e nunca perda sem aviso
            paginas = self._sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=arn)
            copias = sum(len(pagina["Subscriptions"]) for pagina in paginas)
            posicao = self._proxima_posicao()
            self._sns.publish(TopicArn=arn, Message=texto.translate(FORA_DO_PROVEDOR),
                              MessageAttributes=atributos(posicao=posicao))
        return posicao, copias

    def assinar(self, topico, assinatura, max_entregas, visibilidade):
        nome = self._nome(topico, assinatura)
        with self._trava_das_assinaturas, provedor():
            existia = self._existe(nome)
            arn_do_topico = self._sns.create_topic(Name=self._nome(topico))["TopicArn"]
            mortas = self._sqs.create_queue(QueueName=nome + "-mortas")["QueueUrl"]
            self._sqs.set_queue_attributes(QueueUrl=mortas, Attributes={"MessageRetentionPeriod": RETENCAO_MAXIMA})
            url = self._sqs.create_queue(QueueName=nome)["QueueUrl"]
            arn = self._sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
            self._sqs.set_queue_attributes(QueueUrl=url, Attributes={
                "VisibilityTimeout": str(visibilidade), "MessageRetentionPeriod": RETENCAO_MAXIMA,
                "Policy": permissao(arn, arn_do_topico)})
            self._sns.subscribe(TopicArn=arn_do_topico, Protocol="sqs", Endpoint=arn,
                                Attributes={"RawMessageDelivery": "true"})
            # por último: sem etiqueta, a fila que ficou pela metade não conta como assinatura
            self._sqs.tag_queue(QueueUrl=url, Tags={"topico": topico, "assinatura": assinatura,
                                                    "max_entregas": str(max_entregas)})
        self._conhecidas[nome] = Fila(url, mortas, max_entregas, visibilidade)
        return not existia

    def _existe(self, nome):
        try:
            self._buscar(nome)
        except NaoEncontrado:
            return False
        return True

    def _url(self, nome):
        try:
            return self._sqs.get_queue_url(QueueName=nome)["QueueUrl"]
        except ClientError as falha:
            if codigo_de(falha) in FILA_INEXISTENTE:
                return None
            raise

    @contextmanager
    def _fila(self, topico, assinatura):
        """Entrega a fila da assinatura e a esquece se o provedor disser que ela não existe mais."""
        nome = self._nome(topico, assinatura)
        try:
            with provedor():
                fila = self._conhecidas.get(nome) or self._buscar(nome)
                self._conhecidas[nome] = fila
                yield fila
        except NaoEncontrado:
            self._conhecidas.pop(nome, None)
            raise

    def _buscar(self, nome):
        url, mortas = self._url(nome), self._url(nome + "-mortas")
        etiquetas = self._sqs.list_queue_tags(QueueUrl=url).get("Tags", {}) if url and mortas else {}
        if "max_entregas" not in etiquetas:
            raise NaoEncontrado
        lidos = self._sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["VisibilityTimeout"])["Attributes"]
        return Fila(url, mortas, int(etiquetas["max_entregas"]), int(lidos["VisibilityTimeout"]))

    def _receber(self, url, maximo, espera, visibilidade):
        return self._sqs.receive_message(
            QueueUrl=url, MaxNumberOfMessages=min(maximo, LOTE), WaitTimeSeconds=espera,
            VisibilityTimeout=visibilidade, AttributeNames=["ApproximateReceiveCount"],
            MessageAttributeNames=["All"]).get("Messages", [])

    def ler(self, topico, assinatura, maximo, espera):
        lidas = []
        with self._fila(topico, assinatura) as fila:
            while len(lidas) < maximo:
                try:
                    lote = self._receber(fila.url, maximo - len(lidas), 0 if lidas else espera, fila.visibilidade)
                except (ClientError, BotoCoreError):
                    if lidas:  # o que já foi lido gastou entrega e precisa chegar a quem pediu
                        break
                    raise
                if not lote:
                    break
                # conta da chegada, e não do pedido, que pode ter esperado; quem decide o fim é o provedor
                vence = time.monotonic() + fila.visibilidade
                lidas += [self._entregar(fila, mensagem, vence) for mensagem in lote
                          if not self._esgotada(fila, mensagem)]
        return lidas

    def _esgotada(self, fila, mensagem):
        if entregas_de(mensagem) <= fila.max_entregas:
            return False
        try:
            self._enterrar(fila, mensagem, entregas_de(mensagem) - 1, LIMITE_DE_ENTREGAS)
        except (ClientError, BotoCoreError) as falha:  # volta no fim do prazo; as outras do lote seguem
            registrar("aviso", "mensagem esgotada continua na fila", erro=type(falha).__name__)
            self._esquecer(fila)
        return True

    def _esquecer(self, fila):
        """A próxima operação procura a fila de novo e responde 404 se a de mortas foi apagada."""
        for nome in [nome for nome, conhecida in list(self._conhecidas.items()) if conhecida is fila]:
            self._conhecidas.pop(nome, None)

    def _entregar(self, fila, mensagem, vence):
        recibo, agora = "r-" + uuid.uuid4().hex, time.monotonic()
        with self._trava:
            for vencido in [r for r, entrega in self._entregas.items() if entrega.vence <= agora]:
                del self._entregas[vencido]
            self._entregas[recibo] = Entrega(fila, mensagem, vence)
        return {"recibo": recibo, "entregas": entregas_de(mensagem), "evento": json.loads(mensagem["Body"])}

    def _enterrar(self, fila, mensagem, entregas, motivo):
        """Grava nas mortas antes de apagar: uma queda no meio repete a mensagem, e não a perde."""
        self._sqs.send_message(
            QueueUrl=fila.url_das_mortas, MessageBody=mensagem["Body"],
            MessageAttributes=atributos(posicao=atributo(mensagem, "posicao", 0), entregas=entregas,
                                        motivo=json.dumps(motivo), morta_em=instante(time.time())))
        self._apagar(fila.url, mensagem)

    def _apagar(self, url, mensagem):
        self._sqs.delete_message(QueueUrl=url, ReceiptHandle=mensagem["ReceiptHandle"])

    def confirmar(self, topico, assinatura, recibos):
        return self._concluir(topico, assinatura, recibos,
                              lambda fila, mensagem: self._apagar(fila.url, mensagem))

    def rejeitar(self, topico, assinatura, recibos, atraso, definitivo, motivo):
        def enterrar(fila, mensagem):
            self._enterrar(fila, mensagem, entregas_de(mensagem), motivo)

        def devolver(fila, mensagem):
            self._sqs.change_message_visibility(QueueUrl=fila.url, ReceiptHandle=mensagem["ReceiptHandle"],
                                                VisibilityTimeout=atraso)
        return self._concluir(topico, assinatura, recibos, enterrar if definitivo else devolver)

    def _concluir(self, topico, assinatura, recibos, acao):
        feitos, desconhecidos = [], []
        with self._fila(topico, assinatura) as fila:
            for recibo in recibos:
                concluido = self._concluir_um(fila, recibo, acao)
                (feitos if concluido else desconhecidos).append(recibo)
        return feitos, desconhecidos

    def _concluir_um(self, fila, recibo, acao):
        with self._trava:
            entrega = self._entregas.get(recibo)
            if not entrega or entrega.fila.url != fila.url or entrega.vence <= time.monotonic():
                return False
            del self._entregas[recibo]
        try:
            acao(fila, entrega.mensagem)
        except (ClientError, BotoCoreError) as falha:
            if isinstance(falha, ClientError) and codigo_de(falha) in RECIBO_VENCIDO:
                return False
            with self._trava:
                self._entregas[recibo] = entrega  # quem pediu pode tentar de novo com o mesmo recibo
            raise
        return True

    @contextmanager
    def _mortas_em_maos(self, fila, maximo=None):
        """O provedor não lista fila: retém as mortas, entrega todas e devolve as que sobrarem."""
        retidas = []
        with self._trava_das_mortas:
            try:
                while maximo is None or len(retidas) < maximo:
                    falta = LOTE if maximo is None else maximo - len(retidas)
                    lote = self._receber(fila.url_das_mortas, falta, 1, VISIBILIDADE_DA_LISTAGEM)
                    if not lote:
                        break
                    retidas += lote
                yield retidas
            finally:
                for mensagem in retidas:
                    with suppress(ClientError, BotoCoreError):  # a que não voltar agora volta no fim do prazo
                        self._sqs.change_message_visibility(
                            QueueUrl=fila.url_das_mortas, ReceiptHandle=mensagem["ReceiptHandle"], VisibilityTimeout=0)

    def mortas(self, topico, assinatura, maximo):
        with self._fila(topico, assinatura) as fila, self._mortas_em_maos(fila, maximo) as retidas:
            # por posição: uma rejeição repetida depois de falha pode ter gravado duas cópias
            por_posicao = {int(atributo(mensagem, "posicao", 0)): mensagem for mensagem in retidas}
            return [{"posicao": posicao,
                     "entregas": int(atributo(mensagem, "entregas", 0)),
                     "motivo": json.loads(atributo(mensagem, "motivo", '""')),
                     "morta_em": atributo(mensagem, "morta_em", ""),
                     "evento": json.loads(mensagem["Body"])} for posicao, mensagem in sorted(por_posicao.items())]

    def reenviar(self, topico, assinatura, posicao):
        with self._fila(topico, assinatura) as fila, self._mortas_em_maos(fila) as retidas:
            copias = [mensagem for mensagem in retidas if atributo(mensagem, "posicao", "0") == str(posicao)]
            if not copias:
                raise NaoEncontrado
            self._sqs.send_message(QueueUrl=fila.url, MessageBody=copias[0]["Body"],
                                   MessageAttributes=atributos(posicao=posicao))
            for copia in copias:
                self._apagar(fila.url_das_mortas, copia)
                retidas.remove(copia)

    def contagens(self):
        with provedor():
            paginas = self._sqs.get_paginator("list_queues").paginate(QueueNamePrefix=self._prefixo + "-")
            urls = [url for pagina in paginas for url in pagina.get("QueueUrls", [])]
        contagens = []
        for url in urls:
            if url + "-mortas" in urls:
                with suppress(NaoEncontrado), provedor():  # apagada por fora durante a contagem
                    contagens += self._contar(url)
        return contagens

    def _contar(self, url):
        etiquetas = self._sqs.list_queue_tags(QueueUrl=url).get("Tags", {})
        if "assinatura" not in etiquetas:
            return []
        disponiveis, invisiveis = self._quantas(url)
        return [{"topico": etiquetas["topico"], "assinatura": etiquetas["assinatura"],
                 "pendentes": disponiveis, "em_processamento": invisiveis,
                 "mortas": sum(self._quantas(url + "-mortas"))}]

    def _quantas(self, url):
        nomes = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
        lidos = self._sqs.get_queue_attributes(QueueUrl=url, AttributeNames=nomes)["Attributes"]
        return [int(lidos[nome]) for nome in nomes]


def permissao(arn_da_fila, arn_do_topico):
    return json.dumps({"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "sns.amazonaws.com"}, "Action": "sqs:SendMessage",
        "Resource": arn_da_fila, "Condition": {"ArnEquals": {"aws:SourceArn": arn_do_topico}}}]})
