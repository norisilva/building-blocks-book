"""Os modos de falha que o README promete (ADR-02), com o processo de verdade."""

import json
import time

from testes.apoio import CasoComServico, configuracao, destino, esperar, evento


class TesteFalhas(CasoComServico):
    def ids_em(self, topico):
        return [publicado["id"] for publicado in self.transporte.eventos_em(topico)]

    def test_12_14_falha_na_confirmacao_repete_com_o_mesmo_id(self):
        self.transporte.status_por_operacao["confirmacoes"] = 503
        self.subir_pronto()
        self.transporte.enviar(evento())
        self.esperar_contador("rejeitados", 1)
        self.assertEqual(self.saude()["estado"], "degradado")
        self.assertEqual(self.saude()["contadores"]["confirmados"], 0)
        self.transporte.status_por_operacao.clear()
        self.assertEqual(self.esperar_contador("confirmados", 1)["estado"], "ok")
        for topico in ("contabil.saida", "analitico.saida"):
            ids = self.ids_em(topico)
            self.assertGreaterEqual(len(ids), 2)
            self.assertEqual(len(set(ids)), 1)

    def test_12_recibo_vencido_e_aviso_e_nao_falha(self):
        def vencer_uma_vez():
            self.transporte.ao_publicar = lambda: None
            self.transporte.vencer_recibos()

        self.transporte.ao_publicar = vencer_uma_vez
        processo = self.subir_pronto(configuracao(destino("contabil")))
        self.transporte.enviar(evento())
        contadores = self.esperar_contador("confirmados", 1)["contadores"]
        self.assertEqual((contadores["lidos"], contadores["confirmados"]), (2, 1))
        self.assertEqual(contadores["rejeitados"], 0)
        self.assertEqual(len(set(self.ids_em("contabil.saida"))), 1)
        esperar(lambda: any("recibo vencido" in linha for linha in processo.linhas))

    def test_06_queda_entre_publicar_e_confirmar(self):
        self.transporte.status_por_operacao.update({"confirmacoes": 503, "rejeicoes": 503})
        processo = self.subir_pronto()
        self.transporte.enviar(evento())
        esperar(lambda: self.ids_em("analitico.saida"))
        processo.encerrar()
        time.sleep(0.4)  # a leitura pendente do processo morto expira no transporte
        self.transporte.status_por_operacao.clear()
        self.transporte.vencer_recibos()
        self.subir_pronto()
        self.esperar_contador("confirmados", 1)
        for topico in ("contabil.saida", "analitico.saida"):
            self.assertEqual(len(self.ids_em(topico)), 2)
            self.assertEqual(len(set(self.ids_em(topico))), 1)

    def test_01_assinatura_apagada_e_criada_de_novo(self):
        self.subir_pronto()
        self.transporte.assinaturas.clear()
        esperar(lambda: self.transporte.assinaturas)
        self.transporte.enviar(evento())
        self.assertEqual(self.esperar_contador("confirmados", 1)["estado"], "ok")

    def test_10_publicacao_recusada_pelo_conteudo_e_definitiva(self):
        self.subir_pronto()
        for ordem, status in enumerate((400, 413)):
            self.transporte.status_por_topico["analitico.saida"] = status
            self.transporte.enviar(evento())
            saude = self.esperar_contador("definitivos", ordem + 1)
            self.assertEqual(saude["contadores"]["rejeitados"], 0)
            rejeicao = self.transporte.rejeicoes[ordem]
            self.assertTrue(rejeicao["definitivo"])
            self.assertIn("analitico", rejeicao["motivo"])
            self.assertIn(str(status), rejeicao["motivo"])

    def tratar_ate_o_fim(self, ids, max_entregas, por_leitura=10):
        """Trata um lote em que todo `id` começado por "ruim" falha sempre; devolve as mortas."""
        self.transporte.status_por_topico["ruim.saida"] = 503
        self.subir_pronto(configuracao(
            destino("ruim", quando={"caminho": "$.decisao", "igual": "ruim"}),
            destino("contabil", quando={"caminho": "$.decisao", "igual": "aceito"}),
            transporte={"max_entregas": max_entregas},
            leitura={"max": por_leitura, "espera_segundos": 0.2}))
        ruim = {"identificador": "1", "decisao": "ruim"}
        self.transporte.enviar(*(evento(id=nome, data=ruim) if nome.startswith("ruim")
                                 else evento(id=nome) for nome in ids))
        esperar(lambda: len(self.transporte.confirmados + self.transporte.mortas) == len(ids),
                prazo=30)
        self.assertEqual(len(self.transporte.rejeicoes[0]["recibos"]), min(por_leitura, len(ids)))
        return [m["evento"]["id"] for m in self.transporte.mortas]

    def test_14_mensagem_ruim_nao_leva_as_boas_do_lote(self):
        mortas = self.tratar_ate_o_fim(["ruim", "boa1", "boa2"], max_entregas=2)
        self.assertEqual(mortas, ["ruim"])
        self.assertEqual(self.transporte.confirmados, ["boa1", "boa2"])

    def test_14_limite_com_uma_entrega_o_lote_inteiro_vai_para_as_mortas(self):
        mortas = self.tratar_ate_o_fim(["ruim", "boa1", "boa2"], max_entregas=1)
        self.assertEqual(mortas, ["ruim", "boa1", "boa2"])
        self.assertEqual(self.transporte.eventos_em("contabil.saida"), [])

    def test_14_limite_ruins_intercaladas_levam_boas_para_as_mortas(self):
        ids = [f"{tipo}{n}" for n in range(4) for tipo in ("ruim", "boa")]
        mortas = self.tratar_ate_o_fim(ids, max_entregas=3)
        self.assertIn("boa3", mortas)
        self.assertIn("boa0", self.transporte.confirmados)

    def test_14_leitura_de_uma_em_uma_poupa_as_boas(self):
        mortas = self.tratar_ate_o_fim(["ruim0", "boa0", "ruim1", "boa1"], max_entregas=1,
                                       por_leitura=1)
        self.assertEqual(mortas, ["ruim0", "ruim1"])
        self.assertEqual(self.transporte.confirmados, ["boa0", "boa1"])

    def test_14_confirmacao_devolve_o_tamanho_do_lote(self):
        self.transporte.status_por_topico["contabil.saida"] = 503
        self.subir_pronto(configuracao(destino("contabil")))
        self.transporte.enviar(*(evento(id=nome) for nome in "abcd"))
        self.esperar_contador("rejeitados", 4)
        self.transporte.status_por_topico.clear()
        self.esperar_contador("confirmados", 4)
        pedidos = self.transporte.maximos_pedidos
        self.assertIn(1, pedidos)
        self.assertEqual(pedidos[-1], 10)

    def test_05_texto_acentuado_perto_do_limite_e_publicado(self):
        self.subir_pronto(configuracao(destino("contabil")))
        texto = "é" * 125_000
        self.transporte.enviar(evento(data={"identificador": texto}))
        esperar(lambda: self.transporte.confirmados or self.transporte.rejeicoes)
        self.assertEqual(self.transporte.rejeicoes, [])
        (publicado,) = self.transporte.eventos_em("contabil.saida")
        self.assertEqual(publicado["data"]["referencia"], texto)

    def test_05_meio_par_substituto_chega_como_veio(self):
        self.subir_pronto(configuracao(destino("contabil")))
        self.transporte.enviar(evento(data={"identificador": "é\ud800"}))
        esperar(lambda: self.transporte.confirmados or self.transporte.rejeicoes)
        (publicado,) = self.transporte.eventos_em("contabil.saida")
        self.assertEqual(publicado["data"]["referencia"], "é\ud800")

    def test_10_recibo_vencido_na_rejeicao_definitiva_e_so_aviso(self):
        def vencer_uma_vez():
            self.transporte.ao_publicar = lambda: None
            self.transporte.vencer_recibos()

        self.transporte.ao_publicar = vencer_uma_vez
        self.transporte.status_por_topico["contabil.saida"] = 413
        processo = self.subir_pronto(configuracao(destino("contabil")))
        self.transporte.enviar(evento())
        self.esperar_contador("definitivos", 1)
        esperar(lambda: any("em definitivo" in linha for linha in processo.linhas))
        processo.encerrar()
        mensagens = [json.loads(linha)["mensagem"] for linha in processo.linhas]
        self.assertEqual(mensagens.count("mensagem rejeitada em definitivo"), 1)
        self.assertEqual(mensagens.count("recibo vencido na rejeicao definitiva"), 1)

    def test_18_C4_log_das_falhas_e_json_sem_dado_do_evento(self):
        self.transporte.status_por_topico["analitico.saida"] = 503
        self.transporte.assinantes_por_topico["contabil.saida"] = 0
        processo = self.subir_pronto(configuracao(
            destino("contabil", sem_assinante="seguir"), destino("analitico")))
        self.transporte.enviar(evento(data={"identificador": "valor-sigiloso"}),
                               evento(id="b", data={"outro": "valor-sigiloso"}))
        self.esperar_contador("rejeitados", 2)
        self.transporte.status_por_topico.clear()
        self.esperar_contador("definitivos", 1)
        self.esperar_contador("confirmados", 1)
        processo.encerrar()
        mensagens = set()
        for linha in processo.linhas:
            self.assertNotIn("valor-sigiloso", linha)
            registro = json.loads(linha)
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(registro))
            self.assertIn(registro["nivel"], ("info", "aviso", "erro"))
            mensagens.add(registro["mensagem"])
        self.assertLessEqual({"escutando", "assinatura criada", "em pausa",
                              "publicacao sem assinante", "mensagem rejeitada em definitivo"},
                             mensagens)
