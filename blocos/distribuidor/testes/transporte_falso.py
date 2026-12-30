"""Substituto do transporte, em memória, conforme docs/CONTRATO-DO-TRANSPORTE.md."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIMITE_DO_CORPO = 256 * 1024


class TransporteFalso:
    def __init__(self, porta=0):
        self.trava = threading.RLock()
        self.assinaturas = {}
        self.pendentes = []
        self.em_uso = {}
        self.publicados = []
        self.confirmados = []
        self.mortas = []
        self.rejeicoes = []
        self.operacoes = []
        self.leituras = []
        self.maximos_pedidos = []
        self.instantes_de_rejeicao = []
        self.status_por_topico = {}
        self.status_por_operacao = {}
        self.assinantes_por_topico = {}
        self.ao_publicar = lambda: None
        self._recibos = 0
        self._enviados = 0
        self._servidor = ThreadingHTTPServer(("127.0.0.1", porta), self._tratador())
        self._servidor.daemon_threads = True
        self._servidor.handle_error = lambda *_: None  # leitor encerrado no meio da espera
        self.porta = self._servidor.server_address[1]
        self.url = f"http://127.0.0.1:{self.porta}"
        threading.Thread(target=self._servidor.serve_forever, args=(0.05,), daemon=True).start()

    def encerrar(self):
        self._servidor.shutdown()
        self._servidor.server_close()

    def enviar(self, *eventos):
        with self.trava:
            for evento in eventos:
                self._enviados += 1
                self.pendentes.append({"evento": evento, "entregas": 0, "livre_em": 0,
                                       "posicao": self._enviados})

    def vencer_recibos(self):
        """Fim do prazo de visibilidade: o recibo some e a mensagem volta."""
        with self.trava:
            self.pendentes += self.em_uso.values()
            self.em_uso.clear()

    def eventos_em(self, topico):
        with self.trava:
            return [e for t, e in self.publicados if t == topico]

    def _publicar(self, topico, corpo):
        with self.trava:
            self.operacoes.append(("publicar", topico))
            self.ao_publicar()
            status = self.status_por_topico.get(topico, 202)
            if status != 202:
                return status, {}
            self.publicados.append((topico, corpo))
            resposta = {"topico": topico, "posicao": len(self.publicados)}
            assinantes = self.assinantes_por_topico.get(topico, 1)
            if assinantes is not None:
                resposta["assinaturas"] = assinantes
            return 202, resposta

    def _ler(self, corpo):
        limite = time.monotonic() + corpo["espera_segundos"]
        with self.trava:
            self.leituras.append(time.monotonic())
            self.maximos_pedidos.append(corpo["max"])
        while True:
            with self.trava:
                agora = time.monotonic()
                livres = sorted((m for m in self.pendentes if m["livre_em"] <= agora),
                                key=lambda m: m["posicao"])[: corpo["max"]]
                if livres or agora >= limite:
                    return 200, {"mensagens": [self._entregar(m) for m in livres]}
            time.sleep(0.01)

    def _entregar(self, mensagem):
        self.pendentes.remove(mensagem)
        self._recibos += 1
        mensagem["entregas"] += 1
        recibo = f"r-{self._recibos}"
        self.em_uso[recibo] = mensagem
        return {"recibo": recibo, "entregas": mensagem["entregas"], "evento": mensagem["evento"]}

    def _devolver(self, mensagem, max_entregas):
        esgotada = mensagem["entregas"] >= max_entregas
        (self.mortas if esgotada else self.pendentes).append(mensagem)

    def _encerrar_entrega(self, operacao, corpo, max_entregas):
        with self.trava:
            self.operacoes.append((operacao, None))
            if operacao in self.status_por_operacao:
                return self.status_por_operacao[operacao], {}
            conhecidos = [r for r in corpo["recibos"] if r in self.em_uso]
            mensagens = [self.em_uso.pop(r) for r in conhecidos]
            if operacao == "confirmacoes":
                self.confirmados += [m["evento"]["id"] for m in mensagens]
                chave = "confirmados"
            else:
                self.rejeicoes.append(corpo)
                self.instantes_de_rejeicao.append(time.monotonic())
                chave = "rejeitados"
                if not corpo.get("definitivo"):
                    for mensagem in mensagens:
                        mensagem["livre_em"] = time.monotonic() + corpo["atraso_segundos"]
                        self._devolver(mensagem, max_entregas)
            desconhecidos = [r for r in corpo["recibos"] if r not in conhecidos]
            return 200, {chave: conhecidos, "desconhecidos": desconhecidos}

    def _responder(self, metodo, caminho, corpo):
        partes = caminho.strip("/").split("/")
        if metodo == "PUT":
            with self.trava:
                self.assinaturas[(partes[2], partes[4])] = corpo
            return 201, corpo
        if partes[-1] == "mensagens":
            return self._publicar(partes[2], corpo)
        if (partes[2], partes[4]) not in self.assinaturas:
            return 404, {}
        if partes[-1] == "leituras":
            return self._ler(corpo)
        limites = self.assinaturas[(partes[2], partes[4])]
        return self._encerrar_entrega(partes[-1], corpo, limites["max_entregas"])

    def _tratador(falso):
        class Tratador(BaseHTTPRequestHandler):
            def _atender(self):
                bruto = self.rfile.read(int(self.headers["Content-Length"]))
                if len(bruto) > LIMITE_DO_CORPO:
                    status, resposta = 413, {}
                else:
                    status, resposta = falso._responder(self.command, self.path, json.loads(bruto))
                dados = json.dumps(resposta).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            do_POST = do_PUT = _atender

            def log_message(self, *_):
                pass

        return Tratador
