"""Sobe os blocos de verdade com o desafio mínimo desta pasta."""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import publicar_exemplos
from ambiente import NOMES, Ambiente, ErroDeAmbiente, chamar, mesclar

DESAFIO = Path(__file__).parent / "desafio_minimo"
BLOCOS = Path(__file__).resolve().parents[2] / "blocos"
PRAZO = 60


def esperar(condicao):
    limite = time.monotonic() + PRAZO
    while time.monotonic() < limite:
        resultado = condicao()
        if resultado:
            return resultado
        time.sleep(0.1)
    raise AssertionError("a condição não se cumpriu no prazo")


def responde(url):
    try:
        return bool(chamar("GET", f"{url}/saude"))
    except urllib.error.URLError:
        return False


class TesteAmbiente(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporario = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporario.cleanup)
        cls.pasta = Path(temporario.name)
        decisao = cls.pasta / "minha.py"
        decisao.write_text('RESPOSTA = {"decisao": "aceito"}\n', encoding="utf-8")
        cls.linhas = []
        cls.ambiente = cls.enterClassContext(Ambiente(
            DESAFIO, decisao=decisao, ajustes={"ingestao": {"leitura": {"max": 3}}},
            ao_registrar=lambda nome, linha: cls.linhas.append((nome, linha)),
        ))

    def ler(self, topico):
        url = f"{self.ambiente.enderecos['transporte-local']}/v1/topicos/{topico}/assinaturas/conferencia"
        return chamar("POST", f"{url}/leituras", {"max": 10, "espera_segundos": 0})["mensagens"]

    def publicar(self, id_do_evento):
        evento = json.loads((BLOCOS / "ingestao/exemplos/pedido-canal-a.json").read_text(encoding="utf-8"))
        evento["id"] = id_do_evento
        exemplos = self.pasta / id_do_evento
        exemplos.mkdir()
        (exemplos / "pedidos-canal-a.json").write_text(json.dumps([evento]), encoding="utf-8")
        return publicar_exemplos.publicar(exemplos, self.ambiente.enderecos["transporte-local"])

    def test_sobe_todos_e_o_evento_atravessa_com_a_decisao_dada(self):
        self.assertEqual(set(self.ambiente.enderecos), set(NOMES))
        for nome, url in self.ambiente.enderecos.items():
            self.assertTrue(chamar("GET", f"{url}/saude")["pronto"], nome)
        self.assertEqual(self.publicar("evento-1"), {"pedidos.canal-a": 1})
        esperar(lambda: self.ler("contabil.lancamentos"))
        esperar(lambda: self.ler("comunicacoes.envios"))

    def test_ajuste_sobrepoe_so_o_valor_dado(self):
        config = json.loads((self.ambiente.pasta / "configuracao/ingestao.json").read_text(encoding="utf-8"))
        self.assertEqual(config["leitura"], {"max": 3, "espera_segundos": 1})
        self.assertEqual(config["destino"]["url"], f"{self.ambiente.enderecos['produto']}/v1/eventos")

    def test_religar_mantem_porta_e_armazenamento(self):
        url = self.ambiente.enderecos["transporte-local"]
        chamar("PUT", f"{url}/v1/topicos/guardado/assinaturas/conferencia", {})
        self.ambiente.parar("transporte-local")
        self.assertFalse(responde(url))
        self.assertEqual(self.ambiente.caidos(), [])
        self.ambiente.iniciar("transporte-local")
        self.assertEqual(self.ambiente.enderecos["transporte-local"], url)
        self.assertIn("guardado", json.dumps(chamar("GET", f"{url}/v1/topicos")))

    def test_entrega_as_linhas_de_log_a_quem_pediu(self):
        self.assertTrue(any(nome == "produto" and "produto minimo" in linha for nome, linha in self.linhas))

    def test_iniciar_o_que_ja_esta_de_pe_e_nome_desconhecido_sao_erro(self):
        with self.assertRaisesRegex(ErroDeAmbiente, "já está"):
            self.ambiente.iniciar("catalogo")
        with self.assertRaisesRegex(ErroDeAmbiente, "desconhecido"):
            self.ambiente.parar("inexistente")

    def test_transporte_externo_nao_sobe_o_local_e_encerrar_derruba_so_os_proprios(self):
        externo = self.ambiente.enderecos["transporte-local"]
        with Ambiente(DESAFIO, transporte_url=externo) as outro:
            enderecos = dict(outro.enderecos)
            self.assertEqual(enderecos["transporte-local"], externo)
            with self.assertRaisesRegex(ErroDeAmbiente, "externo"):
                outro.parar("transporte-local")
        self.assertFalse(outro.pasta.exists())
        self.assertTrue(responde(externo))
        for nome in set(NOMES) - {"transporte-local"}:
            self.assertFalse(responde(enderecos[nome]), nome)


class TesteFalhas(unittest.TestCase):
    def test_adiado_so_sobe_quando_alguem_o_inicia(self):
        with Ambiente(DESAFIO, adiados=("comunicacao",)) as ambiente:
            self.assertNotIn("comunicacao", ambiente.enderecos)
            ambiente.iniciar("comunicacao")
            self.assertTrue(responde(ambiente.enderecos["comunicacao"]))

    def test_processo_que_nao_sobe_vira_erro_com_o_log_dele_e_nada_fica_de_pe(self):
        ambiente = Ambiente(DESAFIO, ajustes={"distribuidor": {"campo_errado": 1}})
        with self.assertRaisesRegex(ErroDeAmbiente, "(?s)distribuidor.*campo_errado"):
            ambiente.__enter__()
        self.assertFalse(ambiente.pasta.exists())
        self.assertFalse(responde(ambiente.enderecos["transporte-local"]))

    def test_prazo_vencido_vira_erro_de_ambiente(self):
        with mock.patch("ambiente.PRAZO_SEGUNDOS", -1), self.assertRaisesRegex(ErroDeAmbiente, "não abriu a porta"):
            Ambiente(DESAFIO).__enter__()

    def test_porta_ocupada_diz_a_causa_e_a_saida(self):
        with socket.create_server(("127.0.0.1", 0)) as ocupante:
            porta = {"TRANSPORTE_PORTA": str(ocupante.getsockname()[1])}
            with mock.patch.dict(os.environ, porta), self.assertRaisesRegex(ErroDeAmbiente, "em uso.*--portas-livres"):
                Ambiente(DESAFIO, portas_livres=False).__enter__()

    def test_ajuste_de_quem_nao_tem_configuracao_e_erro(self):
        with self.assertRaisesRegex(ErroDeAmbiente, "catalogo"):
            Ambiente(DESAFIO, ajustes={"catalogo": {}})

    def test_mesclar_desce_nos_objetos_e_troca_listas(self):
        self.assertEqual(mesclar({"a": {"b": 1, "c": [1]}}, {"a": {"c": [2]}}), {"a": {"b": 1, "c": [2]}})


class TesteChamar(unittest.TestCase):
    def test_porta_que_nao_e_numero_vira_urlerror(self):
        with self.assertRaisesRegex(urllib.error.URLError, "porta"):
            chamar("GET", "http://127.0.0.1:porta/saude")

    def test_resposta_que_nao_e_http_vira_urlerror(self):
        with socket.create_server(("127.0.0.1", 0)) as servidor:
            linha = threading.Thread(target=self.responder_fora_do_http, args=(servidor,), daemon=True)
            linha.start()
            with self.assertRaises(urllib.error.URLError):
                chamar("GET", f"http://127.0.0.1:{servidor.getsockname()[1]}/saude")
            linha.join(10)

    @staticmethod
    def responder_fora_do_http(servidor):
        conexao, _ = servidor.accept()
        with conexao:
            conexao.recv(4096)
            conexao.sendall(b"isto nao e http\r\n")


if __name__ == "__main__":
    unittest.main()
