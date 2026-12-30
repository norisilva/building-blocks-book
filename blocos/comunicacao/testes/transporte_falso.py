"""Substituto do transporte, conforme docs/CONTRATO-DO-TRANSPORTE.md, só para os testes."""

import json
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Servidor(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        """O processo em teste é morto no meio da leitura; a conexão cortada é esperada."""


class TransporteFalso:
    def __init__(self, porta=0, max_entregas=5):
        self.max_entregas = max_entregas
        self.trava = threading.Lock()
        self.pendentes = []
        self.publicados = []
        self.confirmados = []
        self.rejeicoes = []
        self.mortas = []
        self.entregas = Counter()  # id do evento -> entregas
        self.leituras_max = []
        self.operacoes = []
        self.resposta_publicacao = {"topico": "t", "posicao": 1, "assinaturas": 1}
        self.falhas_de_publicacao = []
        self.falhas_de_confirmacao = []
        self.falhas_de_rejeicao = []
        self.origem_recusada = None  # id de evento cuja publicação sempre falha com 503
        self.recibos_vencidos = False
        self.resposta_da_leitura = None
        self.corpos = []
        self.status_da_leitura = 200
        self._em_maos = {}
        self._recibos = 0
        self._servidor = _Servidor(("127.0.0.1", porta), self._tratador())
        self.porta = self._servidor.server_address[1]
        self.url = f"http://127.0.0.1:{self.porta}"
        threading.Thread(target=self._servidor.serve_forever, args=(0.05,), daemon=True).start()

    def encerrar(self):
        self._servidor.shutdown()
        self._servidor.server_close()

    def entregar(self, *eventos):
        with self.trava:
            self.pendentes += [(0, evento) for evento in eventos]

    def responder(self, rota, pedido):
        operacao = rota.rsplit("/", 1)[-1]
        with self.trava:
            if "/assinaturas/" in rota and operacao not in ("leituras", "confirmacoes", "rejeicoes"):
                self.operacoes.append("assinar")
                return 201, pedido
            self.operacoes.append(operacao)
            return getattr(self, "_" + operacao)(pedido)

    def _mensagens(self, pedido):
        status = self.falhas_de_publicacao.pop(0) if self.falhas_de_publicacao else 202
        if pedido["origemid"] == self.origem_recusada:
            status = 503
        if status != 202:
            return status, {}
        self.publicados.append(pedido)
        return 202, self.resposta_publicacao

    def _leituras(self, pedido):
        if self.status_da_leitura != 200:
            return self.status_da_leitura, {}
        if self.resposta_da_leitura is not None:
            return 200, self.resposta_da_leitura
        self.leituras_max.append(pedido["max"])
        agora = time.monotonic()
        prontos = [item for item in self.pendentes if item[0] <= agora][: pedido["max"]]
        mensagens = []
        for item in prontos:
            self.pendentes.remove(item)
            self._recibos += 1
            self.entregas[item[1]["id"]] += 1
            recibo = f"r-{self._recibos}"
            self._em_maos[recibo] = item[1]
            mensagens.append({"recibo": recibo, "entregas": 1, "evento": item[1]})
        return 200, {"mensagens": mensagens}

    def _confirmacoes(self, pedido):
        if self.falhas_de_confirmacao:
            return self.falhas_de_confirmacao.pop(0), {}
        if self.recibos_vencidos:
            return 200, {"confirmados": [], "desconhecidos": pedido["recibos"]}
        self.confirmados += [self._em_maos.pop(recibo) for recibo in pedido["recibos"]]
        return 200, {"confirmados": pedido["recibos"], "desconhecidos": []}

    def _rejeicoes(self, pedido):
        if self.falhas_de_rejeicao:
            return self.falhas_de_rejeicao.pop(0), {}
        self.rejeicoes.append(pedido)
        if self.recibos_vencidos:
            return 200, {"rejeitados": [], "desconhecidos": pedido["recibos"]}
        for recibo in pedido["recibos"]:
            evento = self._em_maos.pop(recibo)
            if pedido.get("definitivo") or self.entregas[evento["id"]] >= self.max_entregas:
                self.mortas.append(evento)
            else:
                self.pendentes.append((time.monotonic() + pedido["atraso_segundos"], evento))
        return 200, {"rejeitados": pedido["recibos"], "desconhecidos": []}

    def _tratador(falso):
        class Tratador(BaseHTTPRequestHandler):
            def do_POST(self):
                corpo = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                falso.corpos.append(corpo)
                status, resposta = falso.responder(self.path, json.loads(corpo))
                if resposta.get("mensagens") == []:
                    time.sleep(0.02)
                dados = json.dumps(resposta).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            do_PUT = do_POST

            def log_message(self, *_):
                pass

        return Tratador
