import json

from testes.apoio import ComRaizes, gravar_bloco


class TesteHttp(ComRaizes):
    def test_01_02_03_lista_filtra_e_busca(self):
        self.gravar_cenario()
        processo = self.iniciar()

        def nomes(consulta):
            status, _, corpo = processo.obter("/v1/blocos" + consulta)
            self.assertEqual(status, 200)
            return [bloco["nome"] for bloco in corpo["blocos"]]

        self.assertEqual(nomes(""), ["aviso", "envio", "repeticao"])
        self.assertEqual(nomes("?forma=servico-de-rede"), ["repeticao"])
        self.assertEqual(nomes("?busca=IDEMPOT%C3%8ANCIA"), ["repeticao"])
        status, tipo, _ = processo.obter("/v1/blocos?forma=outra")
        self.assertEqual((status, tipo), (422, "application/problem+json"))

    def test_06_07_descritor_e_contrato(self):
        self.gravar_cenario()
        processo = self.iniciar()
        self.assertEqual(processo.obter("/v1/blocos/repeticao")[2]["titulo"], "Idempotência")
        contrato = processo.obter("/v1/blocos/repeticao/contratos/api")[2]
        self.assertEqual(contrato["info"]["title"], "Descrição de repeticao")
        for caminho in ("/v1/blocos/nada", "/v1/blocos/repeticao/contratos/nada", "/v1/blocos/nada/contratos/api", "/x"):
            status, tipo, corpo = processo.obter(caminho)
            self.assertEqual((status, tipo), (404, "application/problem+json"), caminho)
            self.assertTrue(corpo["type"].startswith("urn:bloco:catalogo:erro:"))
            self.assertTrue(corpo["detail"])

    def test_09_saude_degradada_lista_recusado(self):
        gravar_bloco(self.raizes[0], "bom")
        gravar_bloco(self.raizes[0], "ruim", forma="outra")
        status, _, saude = self.iniciar().obter("/saude")
        self.assertEqual((status, saude["estado"]), (200, "degradado"))
        self.assertIn("ruim", saude["recusados"][0]["arquivo"])
        self.assertIn("forma", saude["recusados"][0]["motivo"])

    def test_12_sem_descritor_valido(self):
        processo = self.iniciar()
        status, _, saude = processo.obter("/saude")
        self.assertEqual((status, saude["estado"], saude["pronto"]), (503, "indisponivel", True))
        self.assertEqual(processo.obter("/v1/blocos")[::2], (200, {"blocos": []}))

    def test_c1_c2_anuncio_e_saude(self):
        self.gravar_cenario()
        processo = self.iniciar()
        self.assertEqual(processo.anuncio["bloco"], "catalogo")
        status, _, saude = processo.obter("/saude")
        self.assertEqual((status, saude["bloco"], saude["estado"], saude["pronto"]), (200, "catalogo", "ok", True))
        self.assertIn("versao", saude)

    def test_c3_c4_porta_ocupada_encerra_com_3(self):
        gravar_bloco(self.raizes[0], "ruim", forma="outra")
        segundo = self.iniciar(CATALOGO_PORTA=str(self.iniciar().anuncio["porta"]))
        self.assertEqual(segundo.esperar(), 3)
        self.assertGreaterEqual(len(segundo.linhas_de_log), 2)
        for linha in segundo.linhas_de_log:
            self.assertLessEqual({"quando", "nivel", "bloco", "mensagem"}, set(json.loads(linha)))

    def test_porta_invalida_encerra_com_2(self):
        self.assertEqual(self.iniciar(CATALOGO_PORTA="abc").esperar(), 2)
