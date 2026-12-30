"""Substitutos HTTP dos vizinhos: transporte, produto e idempotencia."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class ServidorFalso:
    def __init__(self):
        self.pedidos = []
        self.trava = threading.RLock()
        falso = self

        class Tratador(BaseHTTPRequestHandler):
            def _atender(self):
                bruto = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                corpo = json.loads(bruto) if bruto else None
                with falso.trava:
                    falso.pedidos.append((self.command, self.path, corpo))
                    status, resposta, cabecalhos = falso.responder(self.command, self.path, corpo)
                dados = resposta if isinstance(resposta, bytes) else json.dumps(resposta).encode()
                if status == 204:
                    dados = b""
                self.send_response(status)
                for nome, valor in cabecalhos.items():
                    self.send_header(nome, valor)
                if status != 204:
                    self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            do_GET = do_POST = do_PUT = do_DELETE = _atender

            def log_message(self, *_):
                pass

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, args=(0.02,), daemon=True).start()

    def fechar(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    def chamadas(self, metodo, trecho=""):
        with self.trava:
            return [p for p in self.pedidos if p[0] == metodo and trecho in p[1]]


class TransporteFalso(ServidorFalso):
    """Uma assinatura por tópico de entrada; guarda o que foi publicado nos demais."""

    def __init__(self):
        self.assinaturas = {}
        self.filas = {}
        self.publicados = []
        self.mortas = []
        self.confirmados = []
        self.rejeicoes = []
        self.resposta_publicacao = (202, {"assinaturas": 1}, {})
        self.fora_do_ar = False
        self.exige_assinatura = False
        self._recibo = 0
        super().__init__()

    def colocar(self, topico, evento):
        with self.trava:
            self.filas.setdefault(topico, []).append({"evento": evento, "entregas": 0, "livre_em": 0})

    def entregas(self, topico):
        with self.trava:
            return [item["entregas"] for item in self.filas[topico]]

    def responder(self, metodo, caminho, corpo):
        if self.fora_do_ar:
            return 500, {}, {}
        partes = caminho.strip("/").split("/")
        topico, acao = partes[2], partes[-1]
        if metodo == "PUT":
            self.assinaturas[topico] = corpo
            return 201, corpo, {}
        if acao == "mensagens":
            if self.resposta_publicacao[0] == 202:
                self.publicados.append((topico, corpo))
            return self.resposta_publicacao
        if self.exige_assinatura and topico not in self.assinaturas:
            return 404, {}, {}
        if acao == "leituras":
            return 200, {"mensagens": self._ler(topico, corpo["max"])}, {}
        for item in self.filas[topico]:
            if item.get("recibo") in corpo["recibos"]:
                item["livre_em"] = time.monotonic() + corpo.get("atraso_segundos", 0)
        if acao == "confirmacoes":
            self.confirmados += corpo["recibos"]
            self._retirar(topico, corpo)
            return 200, {"confirmados": corpo["recibos"], "desconhecidos": []}, {}
        self.rejeicoes.append(corpo)
        if corpo.get("definitivo"):
            self._retirar(topico, corpo)
        self._matar_as_que_chegaram_ao_limite(topico, corpo["recibos"])
        return 200, {"rejeitados": corpo["recibos"], "desconhecidos": []}, {}

    def _matar_as_que_chegaram_ao_limite(self, topico, recibos):
        limite = self.assinaturas[topico]["max_entregas"]
        mortas = [i for i in self.filas[topico] if i.get("recibo") in recibos and i["entregas"] >= limite]
        self.mortas += [i["evento"]["id"] for i in mortas]
        self._retirar(topico, {"recibos": [i["recibo"] for i in mortas]})

    def _retirar(self, topico, corpo):
        self.filas[topico] = [i for i in self.filas[topico] if i.get("recibo") not in corpo["recibos"]]

    def _ler(self, topico, maximo):
        agora = time.monotonic()
        livres = [i for i in self.filas.get(topico, []) if i["livre_em"] <= agora][:maximo]
        for item in livres:
            self._recibo += 1
            item.update(recibo=f"r-{self._recibo}", entregas=item["entregas"] + 1, livre_em=agora + 30)
        return [{k: i[k] for k in ("recibo", "entregas", "evento")} for i in livres]


class ProdutoFalso(ServidorFalso):
    def __init__(self):
        self.resposta = (200, {"resultado": "aceito"}, {})
        self.respostas_por_origem = {}
        self.saude = 200
        self.ao_receber = lambda: None
        super().__init__()

    def responder(self, metodo, caminho, corpo):
        if metodo == "GET":
            return self.saude, {}, {}
        self.ao_receber()
        return self.respostas_por_origem.get(corpo["origemid"], self.resposta)

    @property
    def eventos(self):
        return [corpo for _, _, corpo in self.chamadas("POST")]


class IdempotenciaFalsa(ServidorFalso):
    def __init__(self):
        self.reserva = (201, {"estado": "em_andamento", "dono": "dono-1"}, {})
        self.conclusao = 204
        super().__init__()

    def responder(self, metodo, caminho, corpo):
        if metodo == "PUT":
            return self.reserva
        if metodo == "POST":
            return self.conclusao, {}, {}
        return (200 if metodo == "GET" else 204), {}, {}

    @property
    def donos_concluidos(self):
        return [corpo["dono"] for _, _, corpo in self.chamadas("POST", "/conclusao")]

    @property
    def donos_liberados(self):
        return [parse_qs(urlsplit(c).query)["dono"][0] for _, c, _ in self.chamadas("DELETE")]
