"""Tópicos, assinaturas e entregas em um arquivo SQLite."""
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

LIMITE_DE_ENTREGAS = "limite de entregas"
ESPERA_PELO_ARQUIVO = 2  # segundos, somando a fila interna e a trava de outro programa

ESQUEMA = """
CREATE TABLE IF NOT EXISTS mensagens (
    topico TEXT, posicao INTEGER, evento TEXT NOT NULL,
    PRIMARY KEY (topico, posicao));
CREATE TABLE IF NOT EXISTS assinaturas (
    topico TEXT, assinatura TEXT, max_entregas INTEGER NOT NULL, visibilidade REAL NOT NULL,
    PRIMARY KEY (topico, assinatura));
CREATE TABLE IF NOT EXISTS entregas (
    topico TEXT, assinatura TEXT, posicao INTEGER,
    estado TEXT NOT NULL DEFAULT 'pendente', visivel_em REAL NOT NULL,
    contagem INTEGER NOT NULL DEFAULT 0, recibo TEXT, motivo TEXT, morta_em REAL,
    PRIMARY KEY (topico, assinatura, posicao));
"""


class NaoEncontrado(Exception):
    """Assinatura ou posição inexistente."""


def instante(segundos):
    return datetime.fromtimestamp(segundos, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Armazem:
    def __init__(self, caminho, relogio=time.time):
        self._relogio = relogio
        self._trava = threading.Lock()
        self._conexao = sqlite3.connect(caminho, timeout=ESPERA_PELO_ARQUIVO, check_same_thread=False)
        self._conexao.executescript(ESQUEMA)

    def fechar(self):
        self._conexao.close()

    @contextmanager
    def _transacao(self):
        prazo = time.monotonic() + ESPERA_PELO_ARQUIVO
        if not self._trava.acquire(timeout=ESPERA_PELO_ARQUIVO):
            raise sqlite3.OperationalError("fila do armazenamento sem vazão")
        try:
            restante = max(0, int((prazo - time.monotonic()) * 1000))
            self._conexao.execute(f"PRAGMA busy_timeout = {restante}")
            with self._conexao:
                yield self._conexao
        finally:
            self._trava.release()

    def conferir_escrita(self):
        """Falha se outro programa impede a gravação. Não altera nada."""
        with self._transacao() as sql:
            sql.execute("BEGIN IMMEDIATE")

    def publicar(self, topico, evento):
        """Grava a mensagem e uma entrega por assinatura. Devolve posição e número de cópias."""
        texto = json.dumps(evento, ensure_ascii=False)
        with self._transacao() as sql:
            posicao = sql.execute("SELECT COALESCE(MAX(posicao), 0) + 1 FROM mensagens WHERE topico = ?",
                                  (topico,)).fetchone()[0]
            sql.execute("INSERT INTO mensagens VALUES (?, ?, ?)", (topico, posicao, texto))
            copias = sql.execute(
                "INSERT INTO entregas (topico, assinatura, posicao, visivel_em) "
                "SELECT topico, assinatura, ?, ? FROM assinaturas WHERE topico = ?",
                (posicao, self._relogio(), topico)).rowcount
        return posicao, copias

    def assinar(self, topico, assinatura, max_entregas, visibilidade):
        """Cria a assinatura ou atualiza os parâmetros. Devolve se ela foi criada agora."""
        with self._transacao() as sql:
            atualizadas = sql.execute(
                "UPDATE assinaturas SET max_entregas = ?, visibilidade = ? WHERE topico = ? AND assinatura = ?",
                (max_entregas, visibilidade, topico, assinatura)).rowcount
            if not atualizadas:
                sql.execute("INSERT INTO assinaturas VALUES (?, ?, ?, ?)",
                            (topico, assinatura, max_entregas, visibilidade))
        return not atualizadas

    def ler(self, topico, assinatura, maximo):
        with self._transacao() as sql:
            max_entregas, visibilidade = self._parametros(sql, topico, assinatura)
            agora = self._relogio()
            sql.execute(
                "UPDATE entregas SET estado = 'morta', motivo = ?, morta_em = ?, recibo = NULL "
                "WHERE topico = ? AND assinatura = ? AND estado = 'pendente' AND visivel_em <= ? AND contagem >= ?",
                (LIMITE_DE_ENTREGAS, agora, topico, assinatura, agora, max_entregas))
            disponiveis = sql.execute(
                "SELECT posicao, contagem + 1, evento FROM entregas JOIN mensagens USING (topico, posicao) "
                "WHERE topico = ? AND assinatura = ? AND estado = 'pendente' AND visivel_em <= ? "
                "ORDER BY posicao LIMIT ?", (topico, assinatura, agora, maximo)).fetchall()
            return [self._entregar(sql, (topico, assinatura, posicao), agora + visibilidade, contagem, evento)
                    for posicao, contagem, evento in disponiveis]

    @staticmethod
    def _entregar(sql, chave, visivel_em, contagem, evento):
        recibo = f"r-{uuid.uuid4().hex}"
        sql.execute("UPDATE entregas SET recibo = ?, visivel_em = ?, contagem = ? "
                    "WHERE topico = ? AND assinatura = ? AND posicao = ?", (recibo, visivel_em, contagem, *chave))
        return {"recibo": recibo, "entregas": contagem, "evento": json.loads(evento)}

    def desfazer_leitura(self, topico, assinatura, recibos):
        """Devolve as mensagens cuja resposta não chegou ao leitor, sem gastar entrega."""
        self._encerrar(topico, assinatura, recibos,
                       "UPDATE entregas SET recibo = NULL, contagem = contagem - 1, visivel_em = ?", self._relogio())

    def confirmar(self, topico, assinatura, recibos):
        return self._encerrar(topico, assinatura, recibos, "DELETE FROM entregas")

    def rejeitar(self, topico, assinatura, recibos, atraso, definitivo, motivo):
        agora = self._relogio()
        if definitivo:
            return self._encerrar(topico, assinatura, recibos,
                                  "UPDATE entregas SET estado = 'morta', recibo = NULL, motivo = ?, morta_em = ?",
                                  motivo or "rejeição definitiva", agora)
        return self._encerrar(topico, assinatura, recibos,
                              "UPDATE entregas SET recibo = NULL, visivel_em = ?", agora + atraso)

    def _encerrar(self, topico, assinatura, recibos, comando, *valores):
        """Aplica o comando a cada recibo ainda válido. Devolve os aceitos e os desconhecidos."""
        aceitos, desconhecidos = [], []
        with self._transacao() as sql:
            self._parametros(sql, topico, assinatura)
            for recibo in recibos:
                alteradas = sql.execute(
                    f"{comando} WHERE topico = ? AND assinatura = ? AND recibo = ? AND visivel_em > ?",
                    (*valores, topico, assinatura, recibo, self._relogio())).rowcount
                (aceitos if alteradas else desconhecidos).append(recibo)
        return aceitos, desconhecidos

    def mortas(self, topico, assinatura, maximo):
        with self._transacao() as sql:
            self._parametros(sql, topico, assinatura)
            linhas = sql.execute(
                "SELECT posicao, contagem, motivo, morta_em, evento "
                "FROM entregas JOIN mensagens USING (topico, posicao) "
                "WHERE topico = ? AND assinatura = ? AND estado = 'morta' ORDER BY posicao LIMIT ?",
                (topico, assinatura, maximo)).fetchall()
        return [{"posicao": posicao, "entregas": contagem, "motivo": motivo,
                 "morta_em": instante(morta_em), "evento": json.loads(evento)}
                for posicao, contagem, motivo, morta_em, evento in linhas]

    def reenviar(self, topico, assinatura, posicao):
        with self._transacao() as sql:
            alteradas = sql.execute(
                "UPDATE entregas SET estado = 'pendente', contagem = 0, motivo = NULL, morta_em = NULL, "
                "visivel_em = ? WHERE topico = ? AND assinatura = ? AND posicao = ? AND estado = 'morta'",
                (self._relogio(), topico, assinatura, posicao)).rowcount
        if not alteradas:
            raise NaoEncontrado

    def contagens(self):
        """Pendentes, em processamento e mortas de cada assinatura."""
        with self._transacao() as sql:
            linhas = sql.execute(
                "SELECT topico, assinatura, COUNT(estado), COALESCE(SUM(estado = 'morta'), 0), "
                "COALESCE(SUM(recibo IS NOT NULL AND visivel_em > ?), 0) "
                "FROM assinaturas LEFT JOIN entregas USING (topico, assinatura) "
                "GROUP BY topico, assinatura ORDER BY topico, assinatura", (self._relogio(),)).fetchall()
        return [{"topico": topico, "assinatura": assinatura, "pendentes": total - mortas - em_processamento,
                 "em_processamento": em_processamento, "mortas": mortas}
                for topico, assinatura, total, mortas, em_processamento in linhas]

    def mensagens_por_topico(self):
        with self._transacao() as sql:
            return dict(sql.execute("SELECT topico, COUNT(*) FROM mensagens GROUP BY topico"))

    @staticmethod
    def _parametros(sql, topico, assinatura):
        linha = sql.execute("SELECT max_entregas, visibilidade FROM assinaturas WHERE topico = ? AND assinatura = ?",
                            (topico, assinatura)).fetchone()
        if linha is None:
            raise NaoEncontrado
        return linha
