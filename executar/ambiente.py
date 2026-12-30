"""Sobe o transporte, os blocos e o produto, cada um em seu processo, sem importar código deles."""

import http.client
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

RAIZ = Path(__file__).resolve().parents[1]
PRAZO_SEGUNDOS = 60
PORTA_INDISPONIVEL = 3
PORTA_EM_USO = ("não abriu a porta: ela está em uso, talvez por uma execução anterior que ficou de pé. "
                "Encerre quem a usa ou suba com portas livres (--portas-livres, no subir.py)")
TOPICOS_DE_SAIDA = ("contabil.lancamentos", "analitico.saida", "comunicacoes.envios")
# Sem proxy: os processos escutam na própria máquina.
_ABRIDOR = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ErroDeAmbiente(Exception):
    """O ambiente não subiu ou foi usado de forma errada."""


@dataclass(frozen=True)
class Programa:
    nome: str
    modulo: str
    variavel: str
    pasta: Path | None = None  # sem pasta, roda da cópia do desafio
    tem_configuracao: bool = False


# Quem lê um tópico vem antes de quem publica nele (docs/CONTRATO-DO-TRANSPORTE.md, seção 3).
PROGRAMAS = {programa.nome: programa for programa in (
    Programa("transporte-local", "transporte_local", "TRANSPORTE", RAIZ / "ferramentas/transporte-local"),
    Programa("idempotencia", "idempotencia", "IDEMPOTENCIA", RAIZ / "blocos/idempotencia"),
    Programa("catalogo", "catalogo", "CATALOGO", RAIZ / "blocos/catalogo"),
    Programa("distribuidor", "distribuidor", "DISTRIBUIDOR", RAIZ / "blocos/distribuidor", True),
    Programa("comunicacao", "comunicacao", "COMUNICACAO", RAIZ / "blocos/comunicacao", True),
    Programa("produto", "produto", "PRODUTO"),
    Programa("ingestao", "ingestao", "INGESTAO", RAIZ / "blocos/ingestao", True),
)}
NOMES = tuple(PROGRAMAS)


def chamar(metodo, url, corpo=None, tipo="application/json"):
    """Faz o pedido e devolve o JSON da resposta. Lança URLError se não há resposta de sucesso."""
    dados = None if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8")
    pedido = urllib.request.Request(url, dados, {"Content-Type": tipo}, method=metodo)
    try:
        with _ABRIDOR.open(pedido, timeout=10) as resposta:
            return json.loads(resposta.read() or "null")
    except http.client.HTTPException as erro:  # porta que não é número ou resposta que não é HTTP
        raise urllib.error.URLError(erro) from erro


def mesclar(base, ajuste):
    """Sobrepõe o ajuste à base: desce nos objetos e troca o resto."""
    if not (isinstance(base, dict) and isinstance(ajuste, dict)):
        return ajuste
    return base | {chave: mesclar(base.get(chave), valor) for chave, valor in ajuste.items()}


class _Processo:
    """Um processo e a linha de execução que lê o log dele até o fim."""

    def __init__(self, programa, argumentos, pasta, variaveis, ao_registrar):
        self._nome = programa.nome
        self._ao_registrar = ao_registrar
        self._anuncio = queue.Queue()
        self.ultimas_linhas = deque(maxlen=20)
        self._popen = subprocess.Popen(
            [sys.executable, "-m", programa.modulo, *argumentos], cwd=pasta, env=variaveis,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        self._leitor = threading.Thread(target=self._ler_log, daemon=True)
        self._leitor.start()

    def _ler_log(self):
        for linha in self._popen.stderr:
            self.ultimas_linhas.append(linha.rstrip())
            if (porta := _porta_anunciada(linha)) is not None:
                self._anuncio.put(porta)
            if self._ao_registrar:
                self._ao_registrar(self._nome, linha.rstrip())
        self._anuncio.put(None)

    def esperar_porta(self, prazo):
        """Devolve a porta anunciada, ou None se o processo terminou ou o prazo acabou."""
        try:
            return self._anuncio.get(timeout=max(0, prazo))
        except queue.Empty:
            return None

    def codigo_de_saida(self):
        return self._popen.poll()

    def encerrar(self):
        self._popen.kill()
        self._popen.wait()
        self._leitor.join()
        self._popen.stderr.close()


def _porta_anunciada(linha):
    registro = _ler_objeto(linha)
    return registro.get("porta") if registro.get("mensagem") == "escutando" else None


class Ambiente:
    """Gerenciador de contexto: entra com tudo pronto, menos os adiados, e, na saída, encerra o que iniciou."""

    def __init__(self, desafio: Path, decisao: Path | None = None, portas_livres: bool = True,
                 transporte_url: str | None = None, ajustes: dict | None = None, ao_registrar=None,
                 adiados: tuple[str, ...] = ()):
        self._ajustes = ajustes or {}
        for nome in self._ajustes:
            if not _programa(nome).tem_configuracao:
                raise ErroDeAmbiente(f"{nome} não tem arquivo de configuração para ajustar")
        self._desafio = Path(desafio)
        self._decisao = decisao
        self._portas_livres = portas_livres
        self._transporte_externo = transporte_url is not None
        self._ao_registrar = ao_registrar
        self._adiados = adiados
        self._processos = {}
        self._temporario = None
        self.pasta = None
        self.enderecos: dict[str, str] = {}
        if self._transporte_externo:
            self.enderecos["transporte-local"] = transporte_url.rstrip("/")

    def __enter__(self):
        try:
            self._copiar_desafio()
            if not self._transporte_externo:
                self.iniciar("transporte-local")
            self._assinar_saidas()
            for nome in NOMES[1:]:
                if nome not in self._adiados:
                    self.iniciar(nome)
        except BaseException:
            self.encerrar()
            raise
        return self

    def __exit__(self, *_):
        self.encerrar()

    def iniciar(self, nome):
        """Inicia o processo e espera ele ficar pronto. Religado, mantém a porta e os dados."""
        programa = self._programa_proprio(nome)
        if nome in self._processos:
            raise ErroDeAmbiente(f"{nome} já está iniciado")
        limite = time.monotonic() + PRAZO_SEGUNDOS
        religando = nome in self.enderecos
        while True:
            processo = self._criar_processo(programa)
            self._processos[nome] = processo
            porta = processo.esperar_porta(limite - time.monotonic())
            if porta is not None:
                break
            self.parar(nome)
            # A porta de um processo recém-encerrado pode demorar a ser liberada.
            porta_em_uso = processo.codigo_de_saida() == PORTA_INDISPONIVEL
            if not (religando and porta_em_uso) or time.monotonic() > limite:
                raise _falha(nome, PORTA_EM_USO if porta_em_uso else "não abriu a porta", processo)
            time.sleep(0.2)
        self.enderecos[nome] = f"http://127.0.0.1:{porta}"
        self._esperar_pronto(nome, processo, limite)

    def parar(self, nome):
        """Encerra o processo sem aviso, como uma queda. Parar o que já parou não tem efeito."""
        self._programa_proprio(nome)
        if processo := self._processos.pop(nome, None):
            processo.encerrar()

    def caidos(self):
        """Nomes dos processos que terminaram sem que alguém chamasse parar."""
        return [nome for nome, processo in self._processos.items() if processo.codigo_de_saida() is not None]

    def encerrar(self):
        for nome in reversed(list(self._processos)):
            self.parar(nome)
        if self._temporario:
            self._temporario.cleanup()
            self._temporario = None

    def _programa_proprio(self, nome):
        programa = _programa(nome)
        if nome == "transporte-local" and self._transporte_externo:
            raise ErroDeAmbiente("o transporte é externo e não pertence a este ambiente")
        return programa

    def _copiar_desafio(self):
        self._temporario = tempfile.TemporaryDirectory(prefix="desafio-", ignore_cleanup_errors=True)
        self.pasta = Path(self._temporario.name)
        try:
            for parte in ("produto", "configuracao"):
                shutil.copytree(self._desafio / parte, self.pasta / parte,
                                ignore=shutil.ignore_patterns("__pycache__"))
            if self._decisao:
                shutil.copyfile(self._decisao, self.pasta / "produto/decisao.py")
        except OSError as erro:
            raise ErroDeAmbiente(f"não foi possível copiar o desafio: {erro}") from erro

    def _assinar_saidas(self):
        """Faz o papel dos sistemas que leem as saídas; sem assinante, os blocos recusam publicar."""
        transporte = self.enderecos["transporte-local"]
        for topico in TOPICOS_DE_SAIDA:
            try:
                chamar("PUT", f"{transporte}/v1/topicos/{topico}/assinaturas/conferencia", {})
            except (OSError, ValueError) as erro:
                raise ErroDeAmbiente(f"o transporte em {transporte} não criou a assinatura: {erro}") from erro

    def _criar_processo(self, programa):
        argumentos = ["--config", str(self._escrever_configuracao(programa.nome))] if programa.tem_configuracao else []
        return _Processo(programa, argumentos, programa.pasta or self.pasta,
                         self._variaveis(programa), self._ao_registrar)

    def _variaveis(self, programa):
        variaveis = os.environ | {
            f"{programa.variavel}_HOST": "127.0.0.1",
            f"{programa.variavel}_DADOS": str(self.pasta / "dados" / programa.nome),
            "CATALOGO_RAIZES": str(RAIZ / "blocos"),
        }
        if programa.nome in self.enderecos:
            variaveis[f"{programa.variavel}_PORTA"] = str(urlsplit(self.enderecos[programa.nome]).port)
        elif self._portas_livres:
            variaveis[f"{programa.variavel}_PORTA"] = "0"
        if programa.tem_configuracao:
            variaveis["TRANSPORTE_URL"] = self.enderecos["transporte-local"]
        return variaveis

    def _escrever_configuracao(self, nome):
        caminho = self.pasta / "configuracao" / f"{nome}.json"
        try:
            config = json.loads(caminho.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as erro:
            raise ErroDeAmbiente(f"configuracao/{nome}.json não pode ser lido: {erro}") from erro
        config = mesclar(config, {"transporte": {"url": self.enderecos["transporte-local"]}})
        if "idempotencia" in config:
            config["idempotencia"]["url"] = self.enderecos["idempotencia"]
        for campo in ("url", "saude_url"):
            if campo in config.get("destino", {}):
                rota = urlsplit(config["destino"][campo]).path
                config["destino"][campo] = self.enderecos["produto"] + rota
        config = mesclar(config, self._ajustes.get(nome, {}))
        caminho.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        return caminho

    def _esperar_pronto(self, nome, processo, limite):
        while time.monotonic() < limite and processo.codigo_de_saida() is None:
            if _esta_pronto(self.enderecos[nome]):
                return
            time.sleep(0.05)
        raise _falha(nome, "não ficou pronto", processo)


def _programa(nome):
    if nome not in PROGRAMAS:
        raise ErroDeAmbiente(f"processo desconhecido: {nome}")
    return PROGRAMAS[nome]


def _esta_pronto(url):
    try:
        saude = chamar("GET", f"{url}/saude")
    except urllib.error.HTTPError as erro:
        with erro:  # 503 também traz o corpo da saúde
            saude = _ler_objeto(erro.read())
    except (OSError, ValueError):
        return False
    return saude.get("pronto") is True


def _ler_objeto(texto):
    """Devolve o objeto JSON do texto, ou um objeto vazio."""
    try:
        lido = json.loads(texto)
    except ValueError:
        return {}
    return lido if isinstance(lido, dict) else {}


def _falha(nome, problema, processo):
    log = "\n".join(processo.ultimas_linhas) or "(sem log)"
    return ErroDeAmbiente(f"{nome} {problema}. Últimas linhas do log:\n{log}")
