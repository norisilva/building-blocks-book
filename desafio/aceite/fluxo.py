"""Sobe o desafio, publica os exemplos e confere os critérios 7 a 14 de docs/DESENHO-DO-DESAFIO.md."""
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DESAFIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESAFIO.parent / "executar"))

from ambiente import Ambiente, chamar  # noqa: E402
from publicar_exemplos import publicar  # noqa: E402

from esperado import PEDIDOS, REPETIDOS, SEM_CAMPO  # noqa: E402

ESQUELETO = DESAFIO / "esqueleto"
PRAZO_SEGUNDOS = 60
MAXIMO_DE_MORTAS = 500  # o maior max que o transporte aceita na listagem
ENTRADAS = ("pedidos.canal-a", "pedidos.canal-b", "pedidos.canal-c")
DECIDIDAS, ANALITICO, CONTABIL, ENVIOS = (
    "analises.decididas", "analitico.saida", "contabil.lancamentos", "comunicacoes.envios",
)
SAIDAS = (DECIDIDAS, ANALITICO, CONTABIL, ENVIOS)
CARIMBOS = ("correlacao", "traceparent", "origemtopico", "origemid", "recebidoem", "entregas")
_CURTO = {"leitura": {"espera_segundos": 1}, "pausa": {"inicial_segundos": 0.2, "maxima_segundos": 1}}
AJUSTES = {"ingestao": _CURTO, "distribuidor": _CURTO, "comunicacao": _CURTO}


class AceiteFalhou(Exception):
    """Um critério não foi cumprido."""


def exigir(condicao, mensagem):
    if not condicao:
        raise AceiteFalhou(mensagem)


def esperar(condicao, descricao):
    limite = time.monotonic() + PRAZO_SEGUNDOS
    while not condicao():
        exigir(time.monotonic() < limite, f"em {PRAZO_SEGUNDOS} segundos, não aconteceu: {descricao}")
        time.sleep(0.1)


class Conferencia:
    """Lê as saídas e o estado de um ambiente, no papel de quem está fora dele."""

    def __init__(self, ambiente, topicos=SAIDAS):
        self._ambiente = ambiente
        self._transporte = ambiente.enderecos["transporte-local"]
        self.saidas = {topico: [] for topico in topicos}
        for topico in topicos:
            chamar("PUT", self._assinatura(topico, "conferencia"), {})
        # Um transporte externo pode trazer sobras de outra rodada.
        self.ler()
        self.saidas = {topico: [] for topico in topicos}
        self._mortas_antigas = {(topico, morta["posicao"]) for topico, morta in self._listar_mortas()}

    def _assinatura(self, topico, nome):
        return f"{self._transporte}/v1/topicos/{topico}/assinaturas/{nome}"

    def publicar_exemplos(self):
        publicar(DESAFIO / "exemplos", self._transporte)

    def ler(self):
        """Acumula tudo o que já saiu e devolve as saídas por tópico."""
        for topico, eventos in self.saidas.items():
            url = self._assinatura(topico, "conferencia")
            while mensagens := chamar("POST", f"{url}/leituras", {"max": 100})["mensagens"]:
                chamar("POST", f"{url}/confirmacoes", {"recibos": [m["recibo"] for m in mensagens]})
                eventos.extend(m["evento"] for m in mensagens)
        return self.saidas

    def saude(self, nome):
        try:
            return chamar("GET", f"{self._ambiente.enderecos[nome]}/saude")
        except urllib.error.HTTPError as erro:
            with erro:
                return json.loads(erro.read())

    def contador(self, nome, contador):
        return self.saude(nome)["contadores"][contador]

    def _listar_mortas(self):
        for topico in ENTRADAS:
            try:
                url = f"{self._assinatura(topico, 'produto-analise')}/mortas?max={MAXIMO_DE_MORTAS}"
                mortas = chamar("GET", url)["mortas"]
            except urllib.error.HTTPError as erro:
                with erro:
                    exigir(erro.code == 404, f"a leitura das mortas de {topico} respondeu {erro.code}")
                continue
            exigir(len(mortas) < MAXIMO_DE_MORTAS, f"{topico} já tem {MAXIMO_DE_MORTAS} mensagens mortas ou mais, e a "
                                                   "listagem não alcança as novas; use um transporte vazio")
            for morta in mortas:
                yield topico, morta

    def mortas(self):
        """O motivo de cada mensagem morta desta rodada, pelo id do evento de origem."""
        return {morta["evento"]["id"]: morta.get("motivo") for topico, morta in self._listar_mortas()
                if (topico, morta["posicao"]) not in self._mortas_antigas}

    def esperar_decisoes(self, total, leitores=("distribuidor", "comunicacao")):
        """Espera a decisão de cada pedido e os leitores dados terminarem com todas elas."""
        esperar(lambda: self.contador("ingestao", "publicados") >= total, f"{total} decisões publicadas")
        for nome in leitores:
            esperar(lambda: self.contador(nome, "confirmados") >= total, f"{nome} tratar {total} decisões")
        return self.ler()


def conferir_saidas(saidas, pedidos=PEDIDOS):
    """Critérios 10 a 13. Confere só os tópicos que vieram em saidas."""
    previstos = {
        DECIDIDAS: [pedido.identificador for pedido in pedidos.values()],
        ANALITICO: [pedido.identificador for pedido in pedidos.values()],
        CONTABIL: [pedido.identificador for pedido in pedidos.values() if pedido.decisao == "aceito"],
        ENVIOS: [(pedido.identificador, *envio) for pedido in pedidos.values() for envio in pedido.envios()],
    }
    criterios = {DECIDIDAS: 10, ANALITICO: 11, CONTABIL: 12, ENVIOS: 13}
    conferencias = {DECIDIDAS: _conferir_decidida, ANALITICO: _conferir_analitico,
                    CONTABIL: _conferir_contabil, ENVIOS: _conferir_envio}
    # O conteúdo vem antes da contagem: uma decisão errada explica as contagens que ela muda.
    for topico, eventos in saidas.items():
        for evento in eventos:
            pedido = pedidos.get(evento.get("subject"))
            exigir(pedido, f"critério {criterios[topico]}: {topico} traz {evento.get('subject')}, que não era esperado")
            conferencias[topico](evento["data"], pedido)
    for topico, eventos in saidas.items():
        saiu = Counter((evento["subject"], evento["data"]["canal"], evento["data"]["destinatario"])
                       if topico == ENVIOS else evento["subject"] for evento in eventos)
        previsto = Counter(previstos[topico])
        exigir(saiu == previsto, f"critério {criterios[topico]}: em {topico}, faltam {sorted(previsto - saiu)} "
                                 f"e sobram {sorted(saiu - previsto)}")


def _igual(criterio, pedido, obtido, previsto):
    exigir(obtido == previsto, f"critério {criterio}: {pedido.identificador} saiu como {obtido}; "
                               f"o esperado é {previsto}")


def _conferir_decidida(dados, pedido):
    _igual(10, pedido, dados, pedido.solicitado() | {"decisao": pedido.decisao, "motivo": pedido.motivo})


def _conferir_analitico(dados, pedido):
    exigir(dados.keys() == {"identificador", "decisao", "motivo", "canal_origem", "decidido_em"},
           f"critério 11: o registro analítico traz os campos {sorted(dados)}")
    _igual(11, pedido, (dados["identificador"], dados["decisao"], dados["motivo"], dados["canal_origem"]),
           (pedido.identificador, pedido.decisao, pedido.motivo, pedido.canal))


def _conferir_contabil(dados, pedido):
    _igual(12, pedido, dados, {"referencia": pedido.identificador, "valor_centavos": pedido.valor,
                               "natureza": "analise-aceita"})


def _conferir_envio(dados, pedido):
    modelo = "analise-aceita" if pedido.decisao == "aceito" else "analise-recusada"
    pasta = ESQUELETO / "configuracao/modelos" / modelo
    versao = json.loads((pasta / "modelo.json").read_text(encoding="utf-8"))["versao"]
    _igual(13, pedido, (dados["modelo"], dados["versao_modelo"]), (modelo, versao))
    texto = (pasta / f"{dados['canal']}.txt").read_text(encoding="utf-8")
    texto = texto.replace("{{$.identificador}}", pedido.identificador).replace("{{$.motivo}}", pedido.motivo)
    if dados["canal"] == "email":
        assunto, _, texto = texto.partition("\n")
        _igual(13, pedido, dados.get("assunto"), assunto.removeprefix("Assunto:").strip())
    _igual(13, pedido, dados["corpo"].strip(), texto.strip())


def conferir_entrada(recebidos, mortas):
    """Critérios 7 a 9. recebidos são os eventos que chegaram ao produto."""
    exigir(SEM_CAMPO not in {evento["origemid"] for evento in recebidos},
           f"critério 8: {SEM_CAMPO} não tem o valor e chegou ao produto")
    exigir(list(mortas) == [SEM_CAMPO] and mortas[SEM_CAMPO],
           f"critério 8: só {SEM_CAMPO} deveria estar nas mensagens mortas, com motivo; estão {mortas}")
    chegaram = {evento["data"]["identificador"]: evento["data"] for evento in recebidos}
    previstos = {pedido.identificador: pedido.solicitado() for pedido in PEDIDOS.values()}
    exigir(chegaram == previstos, "critério 7: os pedidos que chegaram ao produto não são os previstos: "
                                  f"{sorted(k for k in chegaram | previstos if chegaram.get(k) != previstos.get(k))}")
    for evento in recebidos:
        ausentes = [campo for campo in CARIMBOS if not evento.get(campo)]
        exigir(not ausentes, f"critério 9: {evento['subject']} chegou ao produto sem {ausentes}")
        pedido = PEDIDOS[evento["subject"]]
        _igual(9, pedido, (evento["origemtopico"], evento["origemid"]), (f"pedidos.{pedido.canal}", pedido.origem_id))


def conferir_correlacao(recebidos, saidas):
    """Critério 14."""
    correlacoes = {evento["subject"]: evento["correlacao"] for evento in recebidos}
    exigir(len(set(correlacoes.values())) == len(correlacoes), "critério 14: pedidos diferentes dividem a correlacao")
    for topico, eventos in saidas.items():
        for evento in eventos:
            exigir(evento.get("correlacao") == correlacoes[evento["subject"]],
                   f"critério 14: {evento['subject']} mudou de correlacao em {topico}")


def exigir_regra_escrita(produto_url):
    """Pede uma decisão ao produto, para o esqueleto falhar logo e com a causa."""
    evento = {"specversion": "1.0", "id": "sondagem", "source": "urn:aceite", "type": "exemplo.analise.solicitada.v1",
              "data": PEDIDOS["pedido-a-001"].solicitado()}
    try:
        chamar("POST", f"{produto_url}/v1/eventos", evento, "application/cloudevents+json")
    except urllib.error.HTTPError as erro:
        with erro:
            problema = json.loads(erro.read())
        exigir(problema["type"] != "urn:produto:erro:regra-nao-escrita",
               "falta escrever a função decidir, no arquivo desafio/esqueleto/produto/decisao.py")
        raise AceiteFalhou(f"o produto respondeu {erro.code} a um pedido válido: {problema.get('detail')}") from None


class _Escuta(BaseHTTPRequestHandler):
    """Fica entre a ingestao e o produto: guarda o evento e repassa o pedido e a resposta."""

    def do_POST(self):
        corpo = self.rfile.read(int(self.headers["Content-Length"]))
        if self.server.produto_url is None:  # a ingestao já está de pé e tenta de novo
            return self._responder(502, "application/json", b"{}")
        self.server.recebidos.append(json.loads(corpo))
        pedido = urllib.request.Request(self.server.produto_url + self.path, corpo,
                                        {"Content-Type": self.headers["Content-Type"]})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(pedido, timeout=10) as resposta:
                self._responder(resposta.status, resposta.headers["Content-Type"], resposta.read())
        except urllib.error.HTTPError as erro:
            with erro:
                self._responder(erro.code, erro.headers["Content-Type"], erro.read())
        except OSError:
            self._responder(502, "application/json", b"{}")

    def _responder(self, status, tipo, corpo):
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *_):
        """Sem log por pedido."""


@contextmanager
def escutar():
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), _Escuta)
    servidor.recebidos = []
    servidor.produto_url = None
    linha = threading.Thread(target=servidor.serve_forever, daemon=True)
    linha.start()
    try:
        yield servidor
    finally:
        servidor.shutdown()
        servidor.server_close()
        linha.join()


def conferir_fluxo(decisao=None, transporte_url=None):
    """Critérios 7 a 14, com tudo de pé."""
    with escutar() as escuta:
        destino = {"destino": {"url": f"http://127.0.0.1:{escuta.server_port}/v1/eventos"}}
        ajustes = AJUSTES | {"ingestao": _CURTO | destino}
        with Ambiente(ESQUELETO, decisao, transporte_url=transporte_url, ajustes=ajustes) as ambiente:
            exigir_regra_escrita(ambiente.enderecos["produto"])
            conferencia = Conferencia(ambiente)
            # Só agora o produto recebe: antes, a decisão de um evento antigo seria descartada como sobra.
            escuta.produto_url = ambiente.enderecos["produto"]
            conferencia.publicar_exemplos()
            esperar(lambda: conferencia.contador("ingestao", "duplicados") >= REPETIDOS, "o repetido ser descartado")
            esperar(conferencia.mortas, f"{SEM_CAMPO} ir para as mensagens mortas")
            saidas = conferencia.esperar_decisoes(len(PEDIDOS))
            conferir_entrada(escuta.recebidos, conferencia.mortas())
            conferir_saidas(saidas)
            conferir_correlacao(escuta.recebidos, saidas)
