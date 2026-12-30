import contextlib
import io
import json
import time
import unittest
from unittest import mock

from ingestao.ciclo import Ciclo
from ingestao.configuracao import validar
from ingestao.saude import Estado
from testes.exemplos import configuracao, evento_a, evento_b
from testes.substitutos import IdempotenciaFalsa, ProdutoFalso, TransporteFalso

TOPICO = "pedidos.canal-a"


class BaseDoCiclo(unittest.TestCase):
    def setUp(self):
        self.transporte, self.produto, self.chaves = TransporteFalso(), ProdutoFalso(), IdempotenciaFalsa()
        for falso in (self.transporte, self.produto, self.chaves):
            self.addCleanup(falso.fechar)
        self.esperas = []
        self.durante_a_espera = lambda: None
        self.log = io.StringIO()
        desvio = contextlib.redirect_stderr(self.log)
        desvio.__enter__()
        self.addCleanup(desvio.__exit__, None, None, None)
        self.montar()

    def montar(self, com_chaves=False, **secoes):
        dados = configuracao(self.transporte.url, self.produto.url, self.chaves.url if com_chaves else None)
        for secao, campos in secoes.items():
            dados[secao].update(campos)
        self.estado = Estado("0.0.0", ["transporte", "destino"] + ["idempotencia"] * com_chaves)
        self.ciclo = Ciclo(validar(dados), self.estado, esperar=self._esperar)
        self.ciclo.preparar()

    def _esperar(self, segundos):
        self.esperas.append(segundos)
        self.durante_a_espera()

    def tratar(self, *eventos):
        for evento in eventos or [evento_a()]:
            self.transporte.colocar(TOPICO, evento)
        self.ciclo.volta()

    def contador(self, nome):
        return self.estado.retrato()["contadores"][nome]

    def conferir_falha_temporaria(self):
        self.assertEqual(self.transporte.confirmados, [])
        rejeicao = self.transporte.rejeicoes[0]
        self.assertEqual((rejeicao["atraso_segundos"], rejeicao["definitivo"]), (0.1, False))
        self.assertEqual(self.esperas[0], 0.1)


class CaminhoPrincipal(BaseDoCiclo):
    def test_13_assina_com_os_parametros(self):
        esperado = {"max_entregas": 5, "visibilidade_segundos": 30}
        self.assertEqual(self.transporte.assinaturas, {TOPICO: esperado, "pedidos.canal-b": esperado})
        self.assertTrue(self.estado.retrato()["pronto"])

    def test_15_dois_formatos_um_dominio(self):
        self.transporte.colocar("pedidos.canal-b", evento_b())
        self.tratar()
        dados = [e["data"] for e in self.produto.eventos]
        self.assertEqual(dados, [
            {"identificador": "pedido-0001", "valor_centavos": 12500, "canal_origem": "canal-a"},
            {"identificador": "pedido-0002", "valor_centavos": 900, "canal_origem": "canal-b"}])

    def test_16_publica_e_so_depois_confirma(self):
        self.tratar()
        topico, saida = self.transporte.publicados[0]
        self.assertEqual((topico, saida["data"]), ("analises.decididas", {"resultado": "aceito"}))
        acoes = [c.rsplit("/", 1)[1] for _, c, _ in self.transporte.chamadas("POST")]
        self.assertLess(acoes.index("mensagens"), acoes.index("confirmacoes"))
        self.assertEqual([self.contador(n) for n in ("lidos", "entregues", "publicados", "confirmados")], [1] * 4)

    def test_17_resposta_204(self):
        self.produto.resposta = (204, {}, {})
        self.tratar()
        self.assertEqual((self.transporte.publicados, len(self.transporte.confirmados)), ([], 1))

    def test_18_resposta_422(self):
        self.produto.resposta = (422, {}, {})
        self.tratar()
        rejeicao = self.transporte.rejeicoes[0]
        self.assertEqual((rejeicao["definitivo"], rejeicao["motivo"]), (True, "recusada pelo destino"))
        self.assertEqual(self.contador("definitivos"), 1)

    def test_19_falha_temporaria_do_destino(self):
        for resposta in ((500, {}, {}), (200, [1], {}), (200, b"nao e json", {}),
                         (200, b'{"r": NaN}', {}), (200, b'{"r": 1e999}', {}), (200, b'{"r": "\\ud800"}', {}),
                         (200, b'{"r": ' + b"[" * 200000 + b"]" * 200000 + b"}", {}), (302, {}, {"Location": "/saude"})):
            with self.subTest(resposta=str(resposta)[:40]):
                self.transporte.rejeicoes.clear()
                self.esperas.clear()
                self.transporte.filas.clear()
                self.montar()
                self.produto.resposta = resposta
                self.tratar()
                self.conferir_falha_temporaria()
                self.assertEqual(self.transporte.publicados, [])

    def test_19_conexao_recusada(self):
        self.montar(destino={"url": "http://127.0.0.1:1/x", "saude_url": self.produto.url + "/saude"})
        self.tratar()
        self.conferir_falha_temporaria()

    def test_19_fim_do_prazo(self):
        self.produto.ao_receber = lambda: time.sleep(0.4)
        self.montar(destino={"tempo_limite_segundos": 0.1})
        self.durante_a_espera = lambda: time.sleep(0.5)
        self.tratar()
        self.conferir_falha_temporaria()
        self.assertEqual(self.transporte.publicados, [])

    def test_20_mapa_nao_converte(self):
        self.tratar(evento_a(data={"pedido": {"id": "valor-secreto"}}))
        rejeicao = self.transporte.rejeicoes[0]
        self.assertTrue(rejeicao["definitivo"])
        self.assertIn("$.pedido.valor", rejeicao["motivo"])
        self.assertNotIn("valor-secreto", rejeicao["motivo"] + self.log.getvalue())
        self.assertEqual(self.produto.eventos, [])

    def test_21_falha_ao_publicar(self):
        self.transporte.resposta_publicacao = (500, {}, {})
        self.tratar()
        self.conferir_falha_temporaria()

    def test_22_sem_assinante(self):
        self.transporte.resposta_publicacao = (202, {"assinaturas": 0}, {})
        self.tratar()
        self.conferir_falha_temporaria()
        self.assertEqual(self.contador("sem_assinante"), 1)
        self.assertIn("publicacao sem assinante", self.log.getvalue())
        self.transporte.filas.clear()
        self.montar(saida={"sem_assinante": "seguir"})
        self.tratar()
        self.assertEqual((len(self.transporte.confirmados), self.contador("sem_assinante")), (1, 1))

    def test_22_contagem_desconhecida(self):
        self.transporte.resposta_publicacao = (202, {}, {})
        self.tratar()
        self.assertEqual(len(self.transporte.confirmados), 1)

    def test_39_log_sem_dado(self):
        self.produto.resposta = (500, {"x": "pedido-0001"}, {})
        self.tratar()
        self.assertNotIn("pedido-0001", self.log.getvalue())
        for linha in self.log.getvalue().splitlines():
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(json.loads(linha)))


class Pausa(BaseDoCiclo):
    def test_23_resto_do_lote_volta_sem_chamar_o_produto(self):
        self.produto.resposta = (500, {}, {})
        self.tratar(evento_a("1"), evento_a("2"), evento_a("3"))
        self.assertEqual(len(self.produto.eventos), 1)
        self.assertEqual([len(r["recibos"]) for r in self.transporte.rejeicoes], [1, 2])
        self.assertEqual({r["atraso_segundos"] for r in self.transporte.rejeicoes}, {0.1})
        self.assertEqual(self.contador("rejeitados"), 3)

    def tratar_ruim_e_boas(self, resposta_ruim):
        self.montar(pausa={"inicial_segundos": 0.01, "maxima_segundos": 0.01})
        self.durante_a_espera = lambda: time.sleep(0.05)
        self.produto.respostas_por_origem = {"ruim": resposta_ruim}
        self.tratar(evento_a("ruim"), evento_a("boa1"), evento_a("boa2"))
        for _ in range(10):
            self.ciclo.volta()
        self.assertEqual(self.transporte.mortas, ["ruim"])
        self.assertEqual([e["origemid"] for _, e in self.transporte.publicados], ["boa1", "boa2"])
        entregas = {e["origemid"]: e["entregas"] for e in self.produto.eventos}
        self.assertEqual(entregas, {"ruim": 5, "boa1": 2, "boa2": 2})

    def test_44_mensagem_ruim_nao_leva_as_boas_para_as_mortas(self):
        self.tratar_ruim_e_boas((500, {}, {}))

    def test_44_depois_de_uma_confirmacao_volta_a_ler_o_lote(self):
        self.tratar_ruim_e_boas((500, {}, {}))
        maximos = [corpo["max"] for _, _, corpo in self.transporte.chamadas("POST", "canal-a/assinaturas")
                   if "max" in corpo]
        self.assertEqual(maximos[:7], [10, 1, 1, 1, 1, 1, 10])

    def test_44_confirmacao_em_outro_topico_nao_devolve_o_lote_ao_topico_da_ruim(self):
        self.montar(pausa={"inicial_segundos": 0.01, "maxima_segundos": 0.01})
        self.durante_a_espera = lambda: time.sleep(0.05)
        self.produto.respostas_por_origem = {"ruim": (500, {}, {})}
        for identificador in ("ruim", "boa1", "boa2"):
            self.transporte.colocar("pedidos.canal-b", {**evento_b(), "id": identificador})
        for volta in range(10):
            self.tratar(evento_a(f"a-{volta}"))
        self.assertEqual(self.transporte.mortas, ["ruim"])
        entregas = {e["origemid"]: e["entregas"] for e in self.produto.eventos if e["origemtopico"] == "pedidos.canal-b"}
        self.assertEqual(entregas, {"ruim": 5, "boa1": 2, "boa2": 2})
        maximos = {canal: [corpo["max"] for _, _, corpo in self.transporte.chamadas("POST", f"{canal}/assinaturas")
                           if "max" in corpo] for canal in ("canal-a", "canal-b")}
        self.assertEqual(maximos, {"canal-a": [10] * 10, "canal-b": [10, 1, 1, 1, 1, 1, 10, 10, 10, 10]})

    def test_45_excecao_inesperada_segue_o_caminho_da_falha_temporaria(self):
        with mock.patch("ingestao.carimbo.saida", side_effect=KeyError("x")):
            self.montar(com_chaves=True)
            self.tratar(evento_a("1"), evento_a("2"))
        self.assertEqual([len(r["recibos"]) for r in self.transporte.rejeicoes], [1, 1])
        self.conferir_falha_temporaria()
        self.assertEqual(self.chaves.donos_liberados, ["dono-1"])
        self.assertIn("evento_id", self.log.getvalue())
        self.assertIn("KeyError", self.log.getvalue())

    def test_45_excecao_inesperada_ao_assinar_vai_para_o_log_e_o_bloco_insiste(self):
        class Fim(BaseException):
            pass

        with mock.patch.object(self.ciclo, "preparar", side_effect=[KeyError("x"), None]), \
                mock.patch.object(self.ciclo, "volta", side_effect=Fim), self.assertRaises(Fim):
            self.ciclo.executar()
        self.assertEqual(self.esperas, [0.1])
        linhas = [json.loads(linha) for linha in self.log.getvalue().splitlines()]
        self.assertEqual((linhas[-1]["nivel"], linhas[-1]["tipo"]), ("erro", "KeyError"))

    def test_24_25_26_sonda_dobra_e_volta(self):
        self.produto.resposta, self.produto.saude = (500, {}, {}), 503
        retratos = []

        def espera():
            retratos.append(self.estado.retrato())
            if len(self.esperas) == 10:
                self.produto.resposta, self.produto.saude = (204, {}, {}), 200

        self.durante_a_espera = espera
        self.transporte.colocar("pedidos.canal-b", evento_b())
        self.tratar()
        self.assertEqual(self.esperas, [0.1, 0.2] + [0.4] * 8)
        self.assertEqual(self.transporte.entregas("pedidos.canal-b"), [0])
        self.assertEqual({(r["estado"], r["dependencias"]["destino"]) for r in retratos}, {("degradado", "indisponivel")})
        self.assertEqual(self.estado.retrato()["estado"], "ok")
        self.ciclo.volta()
        self.produto.resposta = (500, {}, {})
        self.tratar(evento_a("outro"))
        self.assertEqual(self.esperas[-1], 0.1)

    def test_assinatura_perdida_e_recriada_sem_pausa(self):
        self.transporte.exige_assinatura = True
        self.transporte.assinaturas.clear()
        self.ciclo.volta()
        self.assertEqual(set(self.transporte.assinaturas), {TOPICO, "pedidos.canal-b"})
        self.assertEqual(self.estado.retrato()["estado"], "ok")
        self.tratar()
        self.assertEqual(self.contador("confirmados"), 1)

    def test_lote_lento_devolve_o_que_nao_cabe_na_visibilidade(self):
        self.montar(transporte={"visibilidade_segundos": 1})
        self.produto.ao_receber = lambda: time.sleep(0.3)
        self.tratar(*[evento_a(f"a-{n}") for n in range(4)])
        self.assertEqual((self.contador("confirmados"), self.contador("rejeitados")), (2, 2))
        self.assertEqual(self.transporte.rejeicoes[0]["atraso_segundos"], 0)
        self.assertEqual(self.esperas, [])
        self.produto.ao_receber = lambda: None
        self.ciclo.volta()
        self.assertEqual(self.contador("confirmados"), 4)

    def test_transporte_fora_na_leitura_usa_a_leitura_como_sonda(self):
        self.transporte.fora_do_ar = True
        self.ciclo.volta()
        self.ciclo.volta()
        self.assertEqual(self.esperas, [0.1, 0.2])
        self.assertEqual(self.estado.retrato()["dependencias"]["transporte"], "indisponivel")
        self.transporte.fora_do_ar = False
        self.ciclo.volta()
        self.assertEqual(self.estado.retrato()["estado"], "ok")


class ComIdempotencia(BaseDoCiclo):
    def setUp(self):
        super().setUp()
        self.montar(com_chaves=True)

    def test_27_sem_configuracao_nao_chama(self):
        self.montar()
        self.tratar()
        self.assertEqual(self.chaves.pedidos, [])

    def test_28_chave_nova_concluida_com_dono(self):
        self.tratar()
        _, caminho, corpo = self.chaves.chamadas("PUT")[0]
        self.assertEqual(caminho, "/v1/chaves/produto-exemplo:f6b841f3-54cd-58ff-81f4-d914a5af57f5")
        self.assertEqual(corpo, {"reserva_segundos": 60, "validade_segundos": 86400})
        self.assertEqual((self.chaves.donos_concluidos, self.chaves.donos_liberados), (["dono-1"], []))

    def test_29_chave_concluida(self):
        self.chaves.reserva = (200, {"estado": "concluida"}, {})
        self.tratar()
        self.assertEqual((self.produto.eventos, len(self.transporte.confirmados)), ([], 1))
        self.assertEqual(self.contador("duplicados"), 1)

    def test_30_chave_em_andamento(self):
        self.chaves.reserva = (409, {"estado": "em_andamento"}, {"Retry-After": "7"})
        self.tratar()
        self.assertEqual(self.transporte.rejeicoes[0]["atraso_segundos"], 7)
        self.assertEqual((self.produto.eventos, self.esperas), ([], []))

    def test_31_desfecho_da_chave(self):
        self.produto.resposta = (204, {}, {})
        self.tratar()
        self.assertEqual(self.chaves.donos_concluidos, ["dono-1"])
        for produto, publicacao in ((422, 202), (500, 202), (200, 500)):
            with self.subTest(produto=produto, publicacao=publicacao):
                self.transporte.filas.clear()
                self.chaves.pedidos.clear()
                self.chaves.reserva = (201, {"dono": f"dono-{produto}"}, {})
                self.produto.resposta = (produto, {}, {})
                self.transporte.resposta_publicacao = (publicacao, {}, {})
                self.tratar()
                self.assertEqual(self.chaves.donos_liberados, [f"dono-{produto}"])
                self.assertEqual(self.chaves.donos_concluidos, [])

    def test_32_conclusao_que_falha(self):
        self.chaves.conclusao = 503
        self.tratar()
        self.assertEqual(len(self.transporte.confirmados), 1)
        self.assertIn('"aviso"', self.log.getvalue())

    def test_33_indisponivel(self):
        self.chaves.reserva = (503, {}, {})
        self.tratar()
        self.conferir_falha_temporaria()
        self.assertEqual(self.produto.eventos, [])
        self.assertEqual(self.chaves.chamadas("GET")[0][1], "/saude")
        self.transporte.filas.clear()
        self.montar(com_chaves=True, idempotencia={"se_indisponivel": "seguir"})
        self.tratar()
        self.assertIs(self.produto.eventos[0]["duplicidadeverificada"], False)
        self.assertIs(self.transporte.publicados[0][1]["duplicidadeverificada"], False)
        self.assertEqual(self.chaves.donos_concluidos, [])

    def test_46_erro_de_configuracao_nao_e_indisponibilidade(self):
        self.montar(com_chaves=True, idempotencia={"se_indisponivel": "seguir"})
        for status in (400, 404, 422):
            with self.subTest(status=status):
                self.transporte.filas.clear()
                self.chaves.reserva = (status, {}, {})
                self.durante_a_espera = lambda: self.assertEqual(self.estado.retrato()["estado"], "degradado")
                self.tratar()
                self.assertEqual((self.produto.eventos, self.transporte.confirmados), ([], []))
                self.assertEqual(self.estado.retrato()["dependencias"]["idempotencia"], "ok")
                self.assertIn(f"status {status}", self.log.getvalue())


if __name__ == "__main__":
    unittest.main()
