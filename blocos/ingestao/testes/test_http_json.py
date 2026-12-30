import contextlib
import socket
import threading
import time
import unittest

from ingestao.http_json import SemResposta, pedir


class PrazoTotal(unittest.TestCase):
    def servir_em_gotas(self, inicio):
        """Manda o início de uma vez e depois um byte a cada 50 ms, por até 6 segundos."""
        escuta = socket.create_server(("127.0.0.1", 0))
        fim = threading.Event()

        def atender():
            conexao, _ = escuta.accept()
            with conexao, contextlib.suppress(OSError):
                conexao.recv(65536)
                conexao.sendall(inicio)
                for _ in range(120):
                    if fim.wait(0.05):
                        return
                    conexao.sendall(b"a")

        linha = threading.Thread(target=atender, daemon=True)
        linha.start()
        self.addCleanup(escuta.close)
        self.addCleanup(linha.join, 5)
        self.addCleanup(fim.set)
        return f"http://127.0.0.1:{escuta.getsockname()[1]}/"

    def test_19_resposta_em_gotas_nao_estica_o_prazo(self):
        for caso, inicio in (("corpo", b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n"),
                             ("corpo sem tamanho", b"HTTP/1.1 200 OK\r\n\r\n"),
                             ("cabecalho", b"HTTP/1.1 200 OK\r\nX-Lento: ")):
            with self.subTest(caso):
                url = self.servir_em_gotas(inicio)
                comeco = time.monotonic()
                with self.assertRaises(SemResposta):
                    pedir("POST", url, 0.3, {})
                self.assertLess(time.monotonic() - comeco, 3)


if __name__ == "__main__":
    unittest.main()
