import json
import unittest

from testes.apoio import CasoComServico, configuracao, destino, esperar, evento
from testes.transporte_falso import TransporteFalso


class TesteServico(CasoComServico):
    def test_01_C1_C2_17_saude_e_assinatura(self):
        self.subir_pronto()
        self.assertIn(("analises.decididas", "distribuidor-teste"), self.transporte.assinaturas)
        saude = self.saude()
        self.assertEqual((saude["bloco"], saude["versao"], saude["estado"]),
                         ("distribuidor", "1.0.1", "ok"))
        self.assertEqual(saude["dependencias"], {"transporte": "ok"})
        self.assertEqual(set(saude["contadores"]), {
            "lidos", "confirmados", "publicados", "sem_destino", "rejeitados", "definitivos",
            "sem_assinante"})

    def test_02_12_publica_em_todos_e_so_depois_confirma(self):
        self.subir_pronto()
        self.transporte.enviar(evento())
        contadores = self.esperar_contador("confirmados", 1)["contadores"]
        self.assertEqual((contadores["lidos"], contadores["publicados"]), (1, 2))
        self.assertEqual([o for o, _ in self.transporte.operacoes],
                         ["publicar", "publicar", "confirmacoes"])
        for nome in ("contabil", "analitico"):
            (publicado,) = self.transporte.eventos_em(f"{nome}.saida")
            self.assertEqual(publicado["type"], f"exemplo.{nome}.registrado.v1")

    def test_03_04_condicao_e_sem_destino(self):
        self.subir_pronto(configuracao(
            destino("contabil", quando={"caminho": "$.decisao", "igual": "aceito"})))
        self.transporte.enviar(evento(), evento(id="b", data={"identificador": "2"}))
        contadores = self.esperar_contador("confirmados", 2)["contadores"]
        self.assertEqual((contadores["publicados"], contadores["sem_destino"]), (1, 1))

    def test_10_18_campo_ausente_rejeita_em_definitivo(self):
        processo = self.subir_pronto(configuracao(
            destino("contabil"), destino("analitico", mapa={"x": "$.falta"})))
        self.transporte.enviar(evento(data={"identificador": "valor-sigiloso"}))
        self.esperar_contador("definitivos", 1)
        self.assertEqual(self.transporte.publicados, [])
        (rejeicao,) = self.transporte.rejeicoes
        self.assertTrue(rejeicao["definitivo"])
        self.assertIn("analitico", rejeicao["motivo"])
        self.assertIn("$.falta", rejeicao["motivo"])
        self.assertNotIn("valor-sigiloso", rejeicao["motivo"] + "".join(processo.linhas))

    def test_11_14_falha_no_segundo_destino_pausa_e_recupera(self):
        self.transporte.status_por_topico["analitico.saida"] = 503
        self.subir_pronto()
        self.transporte.enviar(evento(), evento(id="b"))
        self.esperar_contador("rejeitados", 4)
        self.assertEqual(self.saude()["estado"], "degradado")
        self.assertEqual(self.transporte.confirmados, [])
        rejeicoes = self.transporte.rejeicoes[:3]
        self.assertEqual([r["atraso_segundos"] for r in rejeicoes], [0.2, 0.4, 0.8])
        self.assertEqual([len(r["recibos"]) for r in rejeicoes], [2, 1, 1])
        for instante, intervalo in zip(self.transporte.instantes_de_rejeicao[:2], (0.2, 0.4)):
            proxima = min(i for i in self.transporte.leituras if i > instante)
            self.assertGreaterEqual(proxima - instante, intervalo * 0.9)
        self.assertEqual(len({e["id"] for e in self.transporte.eventos_em("contabil.saida")
                              if e["origemid"] != "b"}), 1)
        self.transporte.status_por_topico.clear()
        self.assertEqual(self.esperar_contador("confirmados", 2)["estado"], "ok")
        self.transporte.status_por_topico["contabil.saida"] = 503
        anteriores = len(self.transporte.rejeicoes)
        self.transporte.enviar(evento(id="c"))
        esperar(lambda: len(self.transporte.rejeicoes) > anteriores)
        self.assertEqual(self.transporte.rejeicoes[anteriores]["atraso_segundos"], 0.2)

    def test_13_sem_assinante_recusar(self):
        self.transporte.assinantes_por_topico["contabil.saida"] = 0
        self.subir_pronto()
        self.transporte.enviar(evento())
        contadores = self.esperar_contador("rejeitados", 1)["contadores"]
        self.assertEqual((contadores["confirmados"], contadores["publicados"]), (0, 0))
        self.assertGreaterEqual(contadores["sem_assinante"], 1)
        self.transporte.assinantes_por_topico.clear()
        self.esperar_contador("confirmados", 1)

    def test_13_sem_assinante_seguir_e_contagem_desconhecida(self):
        self.transporte.assinantes_por_topico.update({"contabil.saida": 0, "analitico.saida": None})
        processo = self.subir_pronto(configuracao(
            destino("contabil", sem_assinante="seguir"), destino("analitico")))
        self.transporte.enviar(evento())
        contadores = self.esperar_contador("confirmados", 1)["contadores"]
        self.assertEqual((contadores["sem_assinante"], contadores["publicados"]), (1, 2))
        esperar(lambda: any("publicacao sem assinante" in linha for linha in processo.linhas))

    def test_15_19_transporte_fora_ao_iniciar_e_depois(self):
        porta = self.transporte.porta
        self.transporte.encerrar()
        processo = self.subir()
        self.porta = processo.anuncio()["porta"]
        esperar(lambda: self.saude()["dependencias"]["transporte"] != "ok")
        saude = self.saude()
        self.assertEqual((saude["estado"], saude["pronto"]), ("degradado", False))
        self.transporte = TransporteFalso(porta)
        self.transporte.enviar(evento())
        self.assertEqual(self.esperar_contador("confirmados", 1)["contadores"]["rejeitados"], 0)
        esperar(lambda: self.saude()["estado"] == "ok")

    def test_17_leitura_que_da_certo_devolve_a_dependencia_a_ok_antes_da_confirmacao(self):
        self.transporte.status_por_topico["contabil.saida"] = 503
        self.subir_pronto(configuracao(destino("contabil")))
        retratos = []
        self.transporte.enviar(evento())
        esperar(lambda: self.saude()["dependencias"]["transporte"] == "indisponivel")
        self.transporte.ao_publicar = lambda: retratos.append(self.saude())
        self.transporte.status_por_topico.clear()
        self.esperar_contador("confirmados", 1)
        self.assertEqual((retratos[0]["estado"], retratos[0]["dependencias"]),
                         ("degradado", {"transporte": "ok"}))

    def test_15_transporte_cai_com_o_bloco_pronto(self):
        self.subir_pronto()
        self.transporte.encerrar()
        esperar(lambda: self.saude()["estado"] == "degradado")
        self.assertTrue(self.saude()["pronto"])
        self.transporte = TransporteFalso(self.transporte.porta)
        esperar(lambda: self.saude()["estado"] == "ok")
        self.transporte.enviar(evento())
        self.assertEqual(self.esperar_contador("confirmados", 1)["contadores"]["rejeitados"], 0)

    def test_C3_porta_ocupada(self):
        self.subir_pronto()
        self.assertEqual(self.subir(porta=self.porta).codigo_de_saida(), 3)

    def test_16_C4_configuracao_invalida_sai_com_2(self):
        processo = self.subir(configuracao(surpresa=1))
        self.assertEqual(processo.codigo_de_saida(), 2)
        self.assertIn("surpresa", "".join(processo.linhas))
        for linha in processo.linhas:
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(json.loads(linha)))

    def test_16_porta_invalida_no_transporte_sai_com_2(self):
        self.transporte.url = "http://127.0.0.1:xx"
        processo = self.subir()
        self.assertEqual(processo.codigo_de_saida(), 2)
        self.assertIn("transporte.url", "".join(processo.linhas))

    def test_C5_acento_e_marca_de_ordem_de_bytes(self):
        self.subir_pronto(configuracao(
            destino("contabil", mapa={"texto": {"$constante": "análise já concluída"}})),
            codificacao="utf-8-sig")
        self.transporte.enviar(evento())
        self.esperar_contador("confirmados", 1)
        (publicado,) = self.transporte.eventos_em("contabil.saida")
        self.assertEqual(publicado["data"], {"texto": "análise já concluída"})


if __name__ == "__main__":
    unittest.main()
