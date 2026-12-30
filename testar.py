"""Roda os testes de cada pasta do repositório, em processo separado."""

import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

COMANDO = [sys.executable, "-m", "unittest", "discover", "-s", "testes", "-t", "."]
PROCESSOS_SIMULTANEOS = 4


def listar_pastas(raiz):
    pastas = []
    for grupo in ("blocos", "ferramentas"):
        pastas += sorted(
            pasta for pasta in (raiz / grupo).glob("*")
            if pasta.is_dir() and not pasta.name.startswith((".", "_"))
        )
    return [*pastas, raiz / "executar"]


def testar_pasta(pasta):
    """Devolve se a pasta passou e o detalhe da falha."""
    if not (pasta / "testes").is_dir():
        return False, "pasta sem testes/"
    resultado = subprocess.run(
        COMANDO, cwd=pasta, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    # Na 3.11, o unittest devolve 0 mesmo sem encontrar nenhum teste.
    passou = resultado.returncode == 0 and "Ran 0 tests" not in resultado.stdout
    return passou, resultado.stdout


def descrever_sucesso(saida):
    """Diz quantos testes foram pulados: sem isso, "ok" esconderia o que não rodou."""
    pulados = re.search(r"^OK \(.*skipped=(\d+)", saida, re.MULTILINE)
    return f"ok (pulados: {pulados[1]})" if pulados else "ok"


def testar_pastas(raiz):
    """Entrega (pasta, resultado) na ordem da lista. O desafio sobe todos os processos e roda sozinho no fim."""
    pastas = listar_pastas(raiz)
    with ThreadPoolExecutor(PROCESSOS_SIMULTANEOS) as executor:
        yield from zip(pastas, executor.map(testar_pasta, pastas))
    yield raiz / "desafio", testar_pasta(raiz / "desafio")


def principal(raiz):
    houve_falha = False
    for pasta, (passou, detalhe) in testar_pastas(raiz):
        print(pasta.relative_to(raiz).as_posix(), descrever_sucesso(detalhe) if passou else "falhou", flush=True)
        if not passou:
            houve_falha = True
            print(detalhe, file=sys.stderr, flush=True)
    return 1 if houve_falha else 0


if __name__ == "__main__":
    sys.exit(principal(Path(__file__).resolve().parent))
