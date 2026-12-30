import tempfile
import unittest
from pathlib import Path

from testes.processo import evento
from transporte_local.armazem import Armazem, NaoEncontrado


class TesteArmazem(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.caminho = Path(pasta.name) / "transporte.sqlite"
        self.agora = 1000.0
        self.armazem = self.abrir()

    def abrir(self):
        armazem = Armazem(self.caminho, relogio=lambda: self.agora)
        self.addCleanup(armazem.fechar)
        return armazem

    def assinar_e_publicar(self, max_entregas=5, visibilidade=30):
        self.armazem.assinar("t", "a", max_entregas, visibilidade)
        self.armazem.publicar("t", evento())

    def ler(self, maximo=10):
        return self.armazem.ler("t", "a", maximo)

    def test_01_posicao_cresce_por_topico_e_conta_assinaturas(self):
        self.assertEqual(self.armazem.publicar("t", evento()), (1, 0))
        self.armazem.assinar("t", "a", 5, 30)
        self.assertEqual(self.armazem.publicar("t", evento()), (2, 1))
        self.assertEqual(self.armazem.publicar("outro", evento()), (1, 0))

    def test_05_assinar_de_novo_preserva_pendentes_e_atualiza_valores(self):
        self.assertTrue(self.armazem.assinar("t", "a", 5, 30))
        self.armazem.publicar("t", evento())
        self.assertFalse(self.armazem.assinar("t", "a", 5, 2))
        self.assertEqual(len(self.ler()), 1)
        self.agora += 2
        self.assertEqual(len(self.ler()), 1)

    def test_09_e_10_visibilidade_e_reentrega(self):
        self.assinar_e_publicar(visibilidade=0.5)
        primeira = self.ler()[0]
        self.agora += 0.4
        self.assertEqual(self.ler(), [])
        self.agora += 0.2
        segunda = self.ler()[0]
        self.assertEqual((primeira["entregas"], segunda["entregas"]), (1, 2))
        self.assertNotEqual(primeira["recibo"], segunda["recibo"])

    def test_11_confirmada_nao_volta_e_recibo_vencido_e_desconhecido(self):
        self.assinar_e_publicar()
        vencido = self.ler()[0]["recibo"]
        self.agora += 31
        self.assertEqual(self.armazem.confirmar("t", "a", [vencido]), ([], [vencido]))
        valido = self.ler()[0]["recibo"]
        self.assertEqual(self.armazem.confirmar("t", "a", [valido, "nada"]), ([valido], ["nada"]))
        self.agora += 31
        self.assertEqual(self.ler(), [])

    def test_12_rejeicao_com_atraso_fracionado(self):
        self.assinar_e_publicar()
        recibo = self.ler()[0]["recibo"]
        self.assertEqual(self.armazem.rejeitar("t", "a", [recibo], 0.5, False, "x"), ([recibo], []))
        self.assertEqual(self.armazem.confirmar("t", "a", [recibo]), ([], [recibo]))
        self.agora += 0.4
        self.assertEqual(self.ler(), [])
        self.agora += 0.2
        self.assertEqual(self.ler()[0]["entregas"], 2)

    def test_leitura_desfeita_devolve_a_entrega_e_invalida_o_recibo(self):
        self.assinar_e_publicar(max_entregas=1)
        recibo = self.ler()[0]["recibo"]
        self.armazem.desfazer_leitura("t", "a", [recibo])
        self.assertEqual(self.armazem.confirmar("t", "a", [recibo]), ([], [recibo]))
        self.assertEqual(self.ler()[0]["entregas"], 1)

    def test_13_rejeicao_definitiva_guarda_motivo_e_a_com_atraso_nao(self):
        self.assinar_e_publicar(max_entregas=1)
        self.armazem.rejeitar("t", "a", [self.ler()[0]["recibo"]], 0, False, "segredo")
        self.assertEqual(self.ler(), [])
        self.assertEqual(self.armazem.mortas("t", "a", 50)[0]["motivo"], "limite de entregas")
        self.armazem.publicar("t", evento("a-2"))
        self.armazem.rejeitar("t", "a", [self.ler()[0]["recibo"]], 0, True, "formato")
        self.assertEqual(self.armazem.mortas("t", "a", 50)[1]["motivo"], "formato")
        self.assertNotIn(b"segredo", self.caminho.read_bytes())

    def test_14_e_15_limite_de_entregas_leva_as_mortas(self):
        self.assinar_e_publicar(max_entregas=2)
        for _ in range(2):
            self.assertEqual(len(self.ler()), 1)
            self.agora += 31
        self.assertEqual(self.ler(), [])
        self.assertEqual(self.armazem.mortas("t", "a", 50), [{
            "posicao": 1, "entregas": 2, "motivo": "limite de entregas",
            "morta_em": "1970-01-01T00:17:42Z", "evento": evento()}])

    def test_16_reenvio_zera_entregas(self):
        self.assinar_e_publicar()
        self.armazem.rejeitar("t", "a", [self.ler()[0]["recibo"]], 0, True, "x")
        self.armazem.reenviar("t", "a", 1)
        self.assertEqual(self.armazem.mortas("t", "a", 50), [])
        self.assertEqual(self.ler()[0]["entregas"], 1)
        with self.assertRaises(NaoEncontrado):
            self.armazem.reenviar("t", "a", 1)

    def test_19_reabrir_preserva_estado_e_recibo(self):
        self.assinar_e_publicar()
        recibo = self.ler()[0]["recibo"]
        self.armazem.fechar()
        self.armazem = self.abrir()
        self.assertEqual(self.armazem.confirmar("t", "a", [recibo]), ([recibo], []))

    def test_20_contagens_separam_pendente_em_processamento_e_morta(self):
        self.assinar_e_publicar()
        for numero in range(3):
            self.armazem.publicar("t", evento(f"b-{numero}"))
        lidas = self.ler(3)
        self.armazem.rejeitar("t", "a", [lidas[0]["recibo"]], 0, True, "x")
        self.armazem.rejeitar("t", "a", [lidas[1]["recibo"]], 10, False, None)
        self.assertEqual(self.armazem.contagens(), [
            {"topico": "t", "assinatura": "a", "pendentes": 2, "em_processamento": 1, "mortas": 1}])

    def test_22_arquivo_guarda_utf8(self):
        self.armazem.publicar("t", evento(data={"texto": "coração"}))
        self.assertIn("coração".encode("utf-8"), self.caminho.read_bytes())
