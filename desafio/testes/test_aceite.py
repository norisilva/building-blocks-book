"""Roda a prova de ponta a ponta contra a solução, o esqueleto e uma regra errada."""
import copy
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

DESAFIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESAFIO / "aceite"))

import fluxo  # noqa: E402
from esperado import PEDIDOS  # noqa: E402

SOLUCAO = DESAFIO / "solucao-de-referencia/decisao.py"
SEM_REGRA = 'def decidir(pedido):\n    raise NotImplementedError("sem regra")\n'


def rodar_aceite(*argumentos):
    return subprocess.run([sys.executable, str(DESAFIO / "aceite"), *map(str, argumentos)],
                          capture_output=True, text=True, encoding="utf-8", timeout=400)


class TestAceite(unittest.TestCase):
    def test_solucao_passa_tambem_com_falhas(self):
        resultado = rodar_aceite("--decisao", SOLUCAO, "--com-falhas")
        self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)
        self.assertEqual(resultado.stdout.count("ok: "), 7)

    def rodar_com(self, acrescimo):
        """Usa a solução com um acréscimo no fim, para o teste não depender do que o leitor já escreveu."""
        with tempfile.TemporaryDirectory() as pasta:
            decisao = Path(pasta) / "decisao.py"
            decisao.write_text(SOLUCAO.read_text(encoding="utf-8") + "\n\n" + acrescimo, encoding="utf-8")
            return rodar_aceite("--decisao", decisao)

    def test_sem_regra_escrita_falha_e_diz_o_que_falta(self):
        resultado = self.rodar_com(SEM_REGRA)
        self.assertEqual(resultado.returncode, 1)
        self.assertEqual(resultado.stderr.strip(), "aceite falhou: falta escrever a função decidir, "
                                                   "no arquivo desafio/esqueleto/produto/decisao.py")

    def test_regra_errada_falha_e_aponta_o_pedido(self):
        resultado = self.rodar_com('def decidir(pedido):\n    return Decisao(True, "dentro do limite")\n')
        self.assertEqual(resultado.returncode, 1)
        self.assertRegex(resultado.stderr, "critério 10: pedido-")


class TestSolucao(unittest.TestCase):
    def test_testes_da_regra_passam(self):
        resultado = subprocess.run([sys.executable, "-m", "unittest", "test_decisao"], cwd=SOLUCAO.parent,
                                   capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertNotIn("Ran 0 tests", resultado.stderr)


def transporte_com_mortas(mortas):
    """Faz o papel de chamar: a lista dada são as mortas de pedidos.canal-b, e nada mais tem mensagem."""
    def chamar(metodo, url, corpo=None):
        if "/mortas?max=" not in url:
            return {"mensagens": []}
        return {"mortas": mortas[:int(url.rpartition("=")[2])] if "pedidos.canal-b" in url else []}
    return chamar


def morta(posicao):
    return {"posicao": posicao, "motivo": "sem valor", "evento": {"id": f"b-{posicao}"}}


class TestConferencias(unittest.TestCase):
    def conferencia(self, mortas):
        self.enterContext(mock.patch.object(fluxo, "chamar", transporte_com_mortas(mortas)))
        return fluxo.Conferencia(SimpleNamespace(enderecos={"transporte-local": "http://transporte"}))

    def test_encontra_a_morta_nova_depois_de_muitas_antigas(self):
        mortas = [morta(posicao) for posicao in range(60)]
        conferencia = self.conferencia(mortas)
        mortas.append(morta(60))
        self.assertEqual(conferencia.mortas(), {"b-60": "sem valor"})

    def test_mortas_alem_da_listagem_falham_com_a_causa(self):
        with self.assertRaisesRegex(fluxo.AceiteFalhou, "pedidos.canal-b.*500"):
            self.conferencia([morta(posicao) for posicao in range(500)])

    def test_escuta_responde_502_enquanto_o_produto_nao_tem_endereco(self):
        with fluxo.escutar() as escuta:
            with self.assertRaises(urllib.error.HTTPError) as falha:
                fluxo.chamar("POST", f"http://127.0.0.1:{escuta.server_port}/v1/eventos", {})
            with falha.exception as resposta:
                self.assertEqual(resposta.code, 502)
            self.assertEqual(escuta.recebidos, [])

    def decidida(self, identificador):
        pedido = PEDIDOS[identificador]
        dados = pedido.solicitado() | {"decisao": pedido.decisao, "motivo": pedido.motivo}
        return {"subject": identificador, "data": copy.deepcopy(dados)}

    def test_acusa_falta_e_repeticao(self):
        eventos = [self.decidida(nome) for nome in PEDIDOS]
        fluxo.conferir_saidas({fluxo.DECIDIDAS: eventos})
        for errados in (eventos[1:], [*eventos, eventos[0]]):
            with self.subTest(total=len(errados)), self.assertRaisesRegex(fluxo.AceiteFalhou, "pedido-a-001"):
                fluxo.conferir_saidas({fluxo.DECIDIDAS: errados})

    def test_acusa_contato_no_analitico(self):
        dados = {"identificador": "pedido-a-001", "decisao": "aceito", "motivo": "dentro do limite",
                 "canal_origem": "canal-a", "decidido_em": "2030-01-15T12:00:00Z", "contato": {}}
        with self.assertRaisesRegex(fluxo.AceiteFalhou, "critério 11"):
            fluxo.conferir_saidas({fluxo.ANALITICO: [{"subject": "pedido-a-001", "data": dados}]})


if __name__ == "__main__":
    unittest.main()
