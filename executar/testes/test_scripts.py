"""Linha de comando de subir.py e publicar_exemplos.py."""

import os
import queue
import re
import signal
import subprocess
import sys
import threading
import unittest
import urllib.error
from pathlib import Path

from ambiente import NOMES, chamar

PASTA = Path(__file__).resolve().parents[1]
DESAFIO = Path(__file__).parent / "desafio_minimo"
WINDOWS = os.name == "nt"
PRAZO = 90


def rodar(script, *argumentos):
    return subprocess.run([sys.executable, PASTA / script, *argumentos], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=PRAZO)


class TesteSubir(unittest.TestCase):
    def test_imprime_os_enderecos_e_a_interrupcao_encerra_tudo(self):
        processo = subprocess.Popen(
            [sys.executable, PASTA / "subir.py", "--desafio", DESAFIO, "--portas-livres"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0,
        )
        self.addCleanup(processo.stdout.close)
        self.addCleanup(processo.wait)
        self.addCleanup(processo.kill)
        linhas = queue.Queue()
        threading.Thread(target=lambda: [linhas.put(linha) for linha in processo.stdout], daemon=True).start()
        enderecos = {}
        while "Ctrl+C" not in (linha := linhas.get(timeout=PRAZO)):
            if achado := re.match(r"(\S+)\s+(http://\S+)", linha):
                enderecos[achado[1]] = achado[2]
        self.assertEqual(set(enderecos), set(NOMES))
        processo.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
        self.assertEqual(processo.wait(PRAZO), 0)
        for url in enderecos.values():
            with self.assertRaises(urllib.error.URLError):
                chamar("GET", f"{url}/saude")

    def test_transporte_externo_e_url_andam_juntos(self):
        for argumentos in (["--transporte", "externo"], ["--transporte-url", "http://127.0.0.1:1"]):
            resultado = rodar("subir.py", *argumentos)
            self.assertEqual(resultado.returncode, 2)
            self.assertIn("--transporte-url", resultado.stderr)

    def test_desafio_inexistente_da_mensagem_e_codigo_um(self):
        resultado = rodar("subir.py", "--desafio", PASTA / "nao-existe", "--portas-livres")
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("nao-existe", resultado.stderr)
        self.assertNotIn("Traceback", resultado.stderr)


class TestePublicarExemplos(unittest.TestCase):
    def test_transporte_fora_do_ar_da_mensagem_e_codigo_um(self):
        exemplos = DESAFIO.parent / "exemplos_minimos"
        resultado = rodar("publicar_exemplos.py", "--exemplos", exemplos, "--transporte-url", "http://127.0.0.1:1")
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("http://127.0.0.1:1", resultado.stderr)
        self.assertNotIn("Traceback", resultado.stderr)

    def test_porta_que_nao_e_numero_da_mensagem_e_codigo_um(self):
        exemplos = DESAFIO.parent / "exemplos_minimos"
        resultado = rodar("publicar_exemplos.py", "--exemplos", exemplos, "--transporte-url", "http://127.0.0.1:porta")
        self.assertEqual(resultado.returncode, 1)
        self.assertNotIn("Traceback", resultado.stderr)


if __name__ == "__main__":
    unittest.main()
