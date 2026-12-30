import contextlib
import io
import json
import tempfile
import time
import unittest

from comunicacao.ciclo import Ciclo
from comunicacao.configuracao import carregar
from comunicacao.modelos import carregar_modelos
from comunicacao.transporte import Transporte
from testes.apoio import evento, montar_pasta
from testes.transporte_falso import TransporteFalso


class TesteCiclo(unittest.TestCase):
    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        self.pasta = temporaria.name
        self.falso = TransporteFalso()
        self.addCleanup(self.falso.encerrar)
        self.stderr = io.StringIO()
        desvio = contextlib.redirect_stderr(self.stderr)
        desvio.__enter__()
        self.addCleanup(desvio.__exit__, None, None, None)
        self.esperas = []
        self.ciclo = self.criar()

    def criar(self, **mudancas):
        config = carregar(montar_pasta(self.pasta, self.falso.url, **mudancas), {})
        transporte = Transporte(config)
        return Ciclo(config, carregar_modelos(config), transporte, self.esperas.append)

    def contador(self, nome):
        return self.ciclo.situacao()["contadores"][nome]

    def test_10_19_publica_todos_os_canais_e_so_entao_confirma(self):
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertEqual(self.falso.operacoes, ["assinar", "leituras", "mensagens", "mensagens", "confirmacoes"])
        self.assertEqual([p["data"]["canal"] for p in self.falso.publicados], ["sms", "email"])
        self.assertEqual([self.contador(n) for n in ("lidos", "publicados", "confirmados")], [1, 2, 1])

    def test_09_12_sem_regra_e_sem_destinatario_confirmam(self):
        self.falso.entregar(evento(data={"decisao": "outra"}), evento(data={"decisao": "recusado"}))
        self.ciclo.passo()
        self.assertEqual((len(self.falso.confirmados), self.falso.publicados), (2, []))
        self.assertEqual((self.contador("sem_regra"), self.contador("sem_destinatario")), (1, 1))

    def test_17_erro_de_preenchimento_nao_publica_nenhum_canal(self):
        dados = {k: v for k, v in evento()["data"].items() if k != "identificador"}
        self.falso.entregar(evento(data=dados), evento())
        self.ciclo.passo()
        rejeicao, = self.falso.rejeicoes
        self.assertTrue(rejeicao["definitivo"])
        for parte in ("analise-recusada", "sms", "$.identificador"):
            self.assertIn(parte, rejeicao["motivo"])
        self.assertEqual((len(self.falso.publicados), len(self.falso.confirmados)), (2, 1))
        self.assertEqual(self.contador("definitivos"), 1)

    def test_18_21_falha_ao_publicar_pausa_e_se_recupera(self):
        self.falso.falhas_de_publicacao = [503]
        self.falso.entregar(evento(), evento(id="outro"))
        self.ciclo.passo()
        rejeicao, = self.falso.rejeicoes
        self.assertEqual((len(rejeicao["recibos"]), rejeicao["atraso_segundos"]), (2, 0.1))
        self.assertFalse(rejeicao["definitivo"])
        self.assertEqual((self.falso.confirmados, self.esperas, self.contador("rejeitados")), ([], [0.1], 2))
        self.assertEqual(self.ciclo.situacao()["estado"], "degradado")
        self.falso.pendentes = [(0, evento())]
        self.ciclo.passo()
        self.assertEqual(self.ciclo.situacao()["estado"], "ok")
        self.falso.status_da_leitura = 500
        for _ in range(4):
            self.ciclo.passo()
        self.assertEqual(self.esperas, [0.1, 0.1, 0.2, 0.3, 0.3])

    def test_dependencia_do_transporte_so_usa_ok_e_indisponivel(self):
        self.falso.status_da_leitura = 500
        self.ciclo.passo()
        self.assertEqual(self.ciclo.situacao()["dependencias"], {"transporte": "indisponivel"})
        self.falso.status_da_leitura = 200
        self.falso.resposta_publicacao = {"assinaturas": 0}
        self.falso.entregar(evento())
        self.ciclo.passo()
        situacao = self.ciclo.situacao()
        self.assertEqual((situacao["estado"], situacao["dependencias"]), ("degradado", {"transporte": "ok"}))

    def test_25_leitura_vazia_que_da_certo_devolve_a_dependencia_a_ok_e_mantem_o_estado(self):
        self.falso.falhas_de_publicacao = [503]
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertEqual(self.ciclo.situacao()["dependencias"], {"transporte": "indisponivel"})
        self.falso.pendentes = []
        self.ciclo.passo()
        situacao = self.ciclo.situacao()
        self.assertEqual((situacao["estado"], situacao["dependencias"]), ("degradado", {"transporte": "ok"}))

    def test_25_devolucao_que_falha_deixa_a_dependencia_indisponivel(self):
        self.falso.resposta_publicacao = {"assinaturas": 0}
        self.falso.falhas_de_rejeicao = [503]
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertEqual(self.ciclo.situacao()["dependencias"], {"transporte": "indisponivel"})

    def test_20_publicacao_sem_assinante(self):
        self.falso.resposta_publicacao = {"assinaturas": 0}
        for modo, confirmados, somados in (("recusar", 0, 1), ("seguir", 1, 2)):
            with self.subTest(modo):
                self.falso.confirmados.clear()
                self.falso.pendentes = [(0, evento())]
                saida = {"topico": "envios", "tipo": "exemplo.a.v1", "sem_assinante": modo}
                self.ciclo = self.criar(saida=saida)
                self.ciclo.passo()
                self.assertEqual((len(self.falso.confirmados), self.contador("sem_assinante")), (confirmados, somados))
                self.assertEqual([r["atraso_segundos"] for r in self.falso.rejeicoes], [0.1])
        self.assertIn("publicacao sem assinante", self.stderr.getvalue())

    def test_20_resposta_sem_contagem_conta_como_publicada(self):
        self.falso.resposta_publicacao = {}
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertEqual((len(self.falso.confirmados), self.contador("sem_assinante")), (1, 0))

    def test_pedido_recusado_pelo_conteudo_e_definitivo(self):
        self.falso.falhas_de_publicacao = [413]
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertTrue(self.falso.rejeicoes[0]["definitivo"])
        self.assertEqual(self.esperas, [])

    def test_assinatura_que_sumiu_e_recriada(self):
        for status in (404, 200):
            self.falso.status_da_leitura = status
            self.ciclo.passo()
        self.assertEqual(self.falso.operacoes, ["assinar", "leituras"] * 2)
        self.assertEqual(self.ciclo.situacao()["estado"], "ok")

    def test_21_intervalo_dobra_ate_o_maximo_e_a_confirmacao_o_devolve_ao_inicial(self):
        self.falso.falhas_de_publicacao = [503] * 3
        for _ in range(4):
            self.falso.pendentes = [(0, evento())]
            self.ciclo.passo()
        self.assertEqual(self.esperas, [0.1, 0.2, 0.3])
        self.assertEqual([r["atraso_segundos"] for r in self.falso.rejeicoes], [0.1, 0.2, 0.3])
        self.assertEqual(self.ciclo.situacao()["estado"], "ok")
        self.falso.falhas_de_publicacao = [503]
        self.falso.pendentes = [(0, evento())]
        self.ciclo.passo()
        self.assertEqual(self.esperas[-1], 0.1)

    def test_27_mensagem_ruim_nao_leva_as_boas_do_lote_para_as_mortas(self):
        self.ciclo = self.criar(pausa={"inicial_segundos": 0.02, "maxima_segundos": 0.04})
        self.ciclo._esperar = time.sleep
        self.falso.origem_recusada = "ruim"
        self.falso.entregar(*(evento(id=nome) for nome in ("ruim", "boa1", "boa2")))
        limite = time.monotonic() + 15
        while not self.falso.mortas and time.monotonic() < limite:
            self.ciclo.passo()
        self.assertEqual([morta["id"] for morta in self.falso.mortas], ["ruim"])
        self.assertEqual({feita["id"] for feita in self.falso.confirmados}, {"boa1", "boa2"})
        self.assertEqual((self.falso.entregas["boa1"], self.falso.entregas["boa2"]), (2, 2))

    def test_27_le_uma_por_vez_ate_confirmar_mesmo_com_falha_de_leitura_no_meio(self):
        self.falso.falhas_de_publicacao = [503]
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.falso.status_da_leitura = 500
        self.ciclo.passo()
        self.falso.status_da_leitura = 200
        self.falso.pendentes = []
        self.ciclo.passo()
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.ciclo.passo()
        self.assertEqual(self.falso.leituras_max, [10, 1, 1, 10])

    def test_recibo_vencido_nao_conta_como_confirmado_nem_como_definitivo(self):
        self.falso.recibos_vencidos = True
        self.falso.entregar(evento(), evento(data={"decisao": "recusado", "contato": {"telefone": "1"}}))
        self.ciclo.passo()
        self.assertEqual((self.contador("confirmados"), self.contador("definitivos")), (0, 0))
        for operacao in ("confirmar", "rejeitar"):
            self.assertIn(f"recibo vencido ao {operacao}", self.stderr.getvalue())

    def test_leitura_fora_do_contrato_pausa_em_vez_de_derrubar(self):
        for mensagens in (None, {}, [None], [{"evento": {}}], [{"recibo": "r", "evento": None}]):
            with self.subTest(mensagens):
                self.falso.resposta_da_leitura = {"mensagens": mensagens}
                self.esperas.clear()
                self.ciclo.passo()
                self.assertEqual(len(self.esperas), 1)

    def test_texto_que_nao_cabe_em_utf8_e_rejeicao_definitiva(self):
        dados = evento()["data"]
        ruins = (evento(data={**dados, "identificador": "\ud800"}), evento(id="\ud800"), evento(subject="\ud800"))
        self.falso.entregar(*ruins)
        self.ciclo.passo()
        self.assertEqual((self.contador("definitivos"), self.falso.publicados), (3, []))

    def test_acento_vai_ao_transporte_sem_escape(self):
        self.falso.entregar(evento(data={**evento()["data"], "identificador": "á" * 100}))
        self.ciclo.passo()
        pedido = self.falso.publicados[0]
        self.assertIn(json.dumps(pedido, ensure_ascii=False).encode("utf-8"), self.falso.corpos)

    def test_21_nao_le_durante_a_pausa(self):
        leituras = []
        self.ciclo._esperar = lambda _: leituras.append(self.falso.operacoes.count("leituras"))
        self.falso.falhas_de_publicacao = [503]
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertEqual((leituras, self.falso.operacoes.count("leituras")), ([1], 1))

    def test_14_19_falha_ao_confirmar_republica_com_o_mesmo_id(self):
        self.falso.falhas_de_confirmacao = [503]
        self.falso.entregar(evento())
        self.ciclo.passo()
        self.assertEqual((self.falso.confirmados, self.contador("confirmados")), ([], 0))
        self.falso.pendentes = [(0, evento())]
        self.ciclo.passo()
        ids = [pedido["id"] for pedido in self.falso.publicados]
        self.assertEqual((len(ids), ids[:2]), (4, ids[2:]))
        self.assertEqual(self.contador("confirmados"), 1)

    def test_26_log_das_falhas_nao_traz_dado_do_evento(self):
        self.falso.falhas_de_publicacao = [503, 413]
        for _ in range(2):
            self.falso.pendentes = [(0, evento())]
            self.ciclo.passo()
        self.falso.resposta_publicacao = {"assinaturas": 0}
        self.falso.pendentes = [(0, evento())]
        self.ciclo.passo()
        contato = {"telefone": ["+000000001"], "email": "pessoa@example.com"}
        self.falso.pendentes = [(0, evento(data={**evento()["data"], "contato": contato}))]
        self.ciclo.passo()
        log = self.stderr.getvalue()
        for fato in ("status 503", "status 413", "sem assinante", "nao e texto nem numero"):
            self.assertIn(fato, log)
        motivos = "".join(rejeicao["motivo"] for rejeicao in self.falso.rejeicoes)
        for dado in ("+000000001", "pessoa@example.com", "pedido-0001", "aprovada", "recusado\""):
            self.assertNotIn(dado, log + motivos)
