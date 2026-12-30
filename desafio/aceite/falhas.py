"""Critérios 15 a 20 de docs/DESENHO-DO-DESAFIO.md: repetição e falha, cada cenário com o próprio ambiente."""
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fluxo import (AJUSTES, ANALITICO, CONTABIL, DECIDIDAS, ENVIOS, ESQUELETO, Ambiente, Conferencia,
                   conferir_saidas, esperar, exigir)
from esperado import PEDIDOS, REPETIDOS, SEM_CAMPO

AMBIENTES_SIMULTANEOS = 3
PEDIDO_COM_FALHA = "pedido-b-002"
DECISAO_COM_FALHA = f'''

_decidir_original = decidir


def decidir(pedido):
    if pedido["identificador"] == "{PEDIDO_COM_FALHA}":
        raise RuntimeError("falha provocada pelo aceite")
    return _decidir_original(pedido)
'''


def repeticao(decisao):
    with Ambiente(ESQUELETO, decisao, ajustes=AJUSTES) as ambiente:
        conferencia = Conferencia(ambiente)
        conferencia.publicar_exemplos()
        conferencia.publicar_exemplos()
        repetidos = len(PEDIDOS) + 2 * REPETIDOS
        esperar(lambda: conferencia.contador("ingestao", "duplicados") >= repetidos, f"{repetidos} descartes")
        conferir_saidas(conferencia.esperar_decisoes(len(PEDIDOS)))


def idempotencia_parada(decisao):
    _dependencia_parada(decisao, "idempotencia", "idempotencia")


def produto_parado(decisao):
    _dependencia_parada(decisao, "produto", "destino")


def _dependencia_parada(decisao, processo, dependencia):
    with Ambiente(ESQUELETO, decisao, ajustes=AJUSTES) as ambiente:
        conferencia = Conferencia(ambiente)
        ambiente.parar(processo)
        conferencia.publicar_exemplos()
        esperar(lambda: conferencia.saude("ingestao")["dependencias"][dependencia] == "indisponivel",
                f"a ingestao notar a falta de {processo}")
        exigir(not any(conferencia.ler().values()), f"houve decisão com {processo} parado")
        ambiente.iniciar(processo)
        conferir_saidas(conferencia.esperar_decisoes(len(PEDIDOS)))
        esperar(conferencia.mortas, f"{SEM_CAMPO} ir para as mensagens mortas")
        _exigir_mortas(conferencia, {SEM_CAMPO})


def distribuidor_parado(decisao):
    with Ambiente(ESQUELETO, decisao, ajustes=AJUSTES) as ambiente:
        conferencia = Conferencia(ambiente)
        ambiente.parar("distribuidor")
        conferencia.publicar_exemplos()
        saidas = conferencia.esperar_decisoes(len(PEDIDOS), leitores=["comunicacao"])
        conferir_saidas({topico: saidas[topico] for topico in (DECIDIDAS, ENVIOS)})
        exigir(not saidas[CONTABIL] and not saidas[ANALITICO], "houve distribuição com o distribuidor parado")
        ambiente.iniciar("distribuidor")
        conferir_saidas(conferencia.esperar_decisoes(len(PEDIDOS)))


def decidir_com_excecao(decisao):
    with tempfile.TemporaryDirectory() as pasta:
        com_falha = Path(pasta) / "decisao.py"
        original = Path(decisao or ESQUELETO / "produto/decisao.py").read_text(encoding="utf-8-sig")
        com_falha.write_text(original + DECISAO_COM_FALHA, encoding="utf-8")
        with Ambiente(ESQUELETO, com_falha, ajustes=AJUSTES) as ambiente:
            conferencia = Conferencia(ambiente)
            conferencia.publicar_exemplos()
            mortas = {SEM_CAMPO, PEDIDOS[PEDIDO_COM_FALHA].origem_id}
            esperar(lambda: mortas <= conferencia.mortas().keys(), f"{sorted(mortas)} nas mensagens mortas")
            outros = {nome: pedido for nome, pedido in PEDIDOS.items() if nome != PEDIDO_COM_FALHA}
            conferir_saidas(conferencia.esperar_decisoes(len(outros)), outros)
            _exigir_mortas(conferencia, mortas)


def ingestao_antes_do_distribuidor(decisao):
    """Só o primeiro leitor é protegido: com um assinante de pé, a ingestao já publica, e quem assina depois perde."""
    # As tentativas sem assinante gastam entregas, e o distribuidor pode demorar a subir.
    ajustes = AJUSTES | {"ingestao": AJUSTES["ingestao"] | {"transporte": {"max_entregas": 100}}}
    with Ambiente(ESQUELETO, decisao, ajustes=ajustes, adiados=("distribuidor", "comunicacao")) as ambiente:
        conferencia = Conferencia(ambiente, topicos=(ANALITICO, CONTABIL))
        conferencia.publicar_exemplos()
        esperar(lambda: conferencia.contador("ingestao", "sem_assinante") >= 1, "a recusa por falta de assinante")
        exigir(conferencia.contador("ingestao", "publicados") == 0, "a ingestao deu por publicado sem assinante")
        ambiente.iniciar("distribuidor")
        conferir_saidas(conferencia.esperar_decisoes(len(PEDIDOS), leitores=["distribuidor"]))


def _exigir_mortas(conferencia, previstas):
    mortas = conferencia.mortas()
    exigir(mortas.keys() == previstas, f"nas mensagens mortas deveriam estar só {sorted(previstas)}; estão {mortas}")


CENARIOS = {
    "critério 15, evento repetido": repeticao,
    "critério 16, idempotencia parada e religada": idempotencia_parada,
    "critério 17, produto parado e religado": produto_parado,
    "critério 18, distribuidor parado e religado": distribuidor_parado,
    "critério 19, decidir com exceção": decidir_com_excecao,
    "critério 20, ingestao antes do distribuidor": ingestao_antes_do_distribuidor,
}


def rodar(decisao):
    """Entrega (nome, falha ou None) de cada cenário, na ordem dos critérios."""
    with ThreadPoolExecutor(AMBIENTES_SIMULTANEOS) as executor:
        futuros = {nome: executor.submit(cenario, decisao) for nome, cenario in CENARIOS.items()}
        for nome, futuro in futuros.items():
            yield nome, futuro.exception()
