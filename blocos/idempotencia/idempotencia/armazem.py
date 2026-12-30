"""Armazenamento das chaves: a interface de quatro operações e a versão sobre SQLite."""
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

EM_ANDAMENTO = "em_andamento"
CONCLUIDA = "concluida"
# Curto, porque os pedidos esperam em fila enquanto outro processo trava o arquivo.
# É o prazo pedido ao SQLite; no Windows, a espera real chega a cerca de 1,8 s.
ESPERA_DO_ARQUIVO_SEGUNDOS = 1


class NaoEncontrada(Exception):
    """A chave não existe ou venceu."""


class DonoDiferente(Exception):
    """O dono informado não é o da reserva."""


class JaConcluida(Exception):
    """A chave já foi concluída e não pode ser liberada."""


class ArmazenamentoIndisponivel(Exception):
    """O armazenamento não pôde ser lido ou escrito."""


@dataclass(frozen=True)
class Registro:
    estado: str
    dono: str
    expira_em: float
    validade_segundos: float


@dataclass(frozen=True)
class Reserva:
    registro: Registro
    nova: bool
    restante_segundos: float


class Armazem(Protocol):
    def reservar(self, chave: str, reserva_segundos: float, validade_segundos: float) -> Reserva: ...

    def concluir(self, chave: str, dono: str) -> bool:
        """Devolve se o estado mudou."""

    def liberar(self, chave: str, dono: str) -> bool:
        """Devolve se havia reserva para liberar."""

    def consultar(self, chave: str) -> Registro: ...


class ArmazemSqlite:
    """Abre o arquivo a cada operação, para que arquivo perdido ou ilegível apareça como falha."""

    def __init__(self, arquivo: Path, relogio=time.time):
        self._relogio = relogio
        self._trava = threading.Lock()
        try:
            arquivo.parent.mkdir(parents=True, exist_ok=True)
            arquivo.touch()
        except OSError as erro:
            raise ArmazenamentoIndisponivel from erro
        self._endereco = f"{arquivo.resolve().as_uri()}?mode=rw"
        with self._transacao() as banco:
            banco.execute(
                "CREATE TABLE IF NOT EXISTS chaves (chave TEXT PRIMARY KEY, estado TEXT NOT NULL,"
                " dono TEXT NOT NULL, expira_em REAL NOT NULL, validade_segundos REAL NOT NULL)"
            )
            banco.execute("DELETE FROM chaves WHERE expira_em <= ?", (self._relogio(),))

    def reservar(self, chave, reserva_segundos, validade_segundos):
        with self._transacao() as banco:
            agora = self._relogio()
            self._apagar_se_vencida(banco, chave, agora)
            nova = banco.execute(
                "INSERT INTO chaves VALUES (?, ?, ?, ?, ?) ON CONFLICT (chave) DO NOTHING",
                (chave, EM_ANDAMENTO, secrets.token_hex(16), agora + reserva_segundos, validade_segundos),
            ).rowcount == 1
            registro = self._ler(banco, chave)
            return Reserva(registro, nova, registro.expira_em - agora)

    def concluir(self, chave, dono):
        with self._transacao() as banco:
            agora = self._relogio()
            self._apagar_se_vencida(banco, chave, agora)
            registro = self._ler(banco, chave)
            if registro.dono != dono:
                raise DonoDiferente
            if registro.estado == CONCLUIDA:
                return False
            banco.execute(
                "UPDATE chaves SET estado = ?, expira_em = ? WHERE chave = ?",
                (CONCLUIDA, agora + registro.validade_segundos, chave),
            )
            return True

    def liberar(self, chave, dono):
        with self._transacao() as banco:
            self._apagar_se_vencida(banco, chave, self._relogio())
            try:
                registro = self._ler(banco, chave)
            except NaoEncontrada:
                return False
            if registro.estado == CONCLUIDA:
                raise JaConcluida
            if registro.dono != dono:
                raise DonoDiferente
            banco.execute("DELETE FROM chaves WHERE chave = ?", (chave,))
            return True

    def consultar(self, chave):
        with self._transacao() as banco:
            registro = self._ler(banco, chave)
            if registro.expira_em <= self._relogio():
                raise NaoEncontrada
            return registro

    def verificar(self):
        """Levanta ArmazenamentoIndisponivel se o arquivo não puder ser lido."""
        with self._transacao() as banco:
            banco.execute("SELECT 1 FROM chaves LIMIT 1").fetchone()

    @contextmanager
    def _transacao(self):
        """Uma transação por vez. Erro de regra desfaz a transação; erro do banco vira indisponibilidade."""
        try:
            with self._trava, closing(self._conectar()) as banco:
                banco.execute("BEGIN IMMEDIATE")
                yield banco
                banco.execute("COMMIT")
        except sqlite3.Error as erro:
            raise ArmazenamentoIndisponivel from erro

    def _conectar(self):
        return sqlite3.connect(
            self._endereco, uri=True, isolation_level=None, timeout=ESPERA_DO_ARQUIVO_SEGUNDOS)

    @staticmethod
    def _apagar_se_vencida(banco, chave, agora):
        banco.execute("DELETE FROM chaves WHERE chave = ? AND expira_em <= ?", (chave, agora))

    @staticmethod
    def _ler(banco, chave):
        linha = banco.execute(
            "SELECT estado, dono, expira_em, validade_segundos FROM chaves WHERE chave = ?", (chave,)
        ).fetchone()
        if linha is None:
            raise NaoEncontrada
        return Registro(*linha)
