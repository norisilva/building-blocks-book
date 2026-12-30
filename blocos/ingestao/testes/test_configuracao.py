import json
import tempfile
import unittest
from pathlib import Path

from ingestao.configuracao import ErroDeConfiguracao, carregar
from testes.exemplos import configuracao


class Configuracao(unittest.TestCase):
    def carregar(self, dados, ambiente=None, codificacao="utf-8"):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta, "c.json")
            arquivo.write_text(json.dumps(dados, ensure_ascii=False), encoding=codificacao)
            return carregar(arquivo, ambiente or {})

    def recusar(self, campo, **mudancas):
        dados = {**configuracao(), **mudancas}
        dados = {k: v for k, v in dados.items() if v is not None}
        with self.subTest(campo=campo), self.assertRaises(ErroDeConfiguracao) as erro:
            self.carregar(dados)
        self.assertIn(campo, str(erro.exception))

    def test_34_obrigatorios(self):
        self.recusar("assinatura", assinatura=None)
        self.recusar("entradas", entradas=[])
        self.recusar("destino.url", destino={})
        self.recusar("saida", saida=None)

    def test_34_transporte_opcional_e_precedencia(self):
        dados = configuracao()
        self.assertEqual(self.carregar(dados, {"TRANSPORTE_URL": "http://t:1"})["transporte"]["url"], "http://t:1")
        del dados["transporte"]
        self.assertEqual(self.carregar(dados)["transporte"], {
            "url": "http://127.0.0.1:8090", "max_entregas": 5, "visibilidade_segundos": 30})

    def test_35_regras_entre_campos(self):
        base = configuracao()
        entrada = base["entradas"][0]
        self.recusar("destino.tempo_limite_segundos", destino={"url": "http://p", "tempo_limite_segundos": 30})
        self.recusar("idempotencia.reserva_segundos", idempotencia={"url": "http://i", "reserva_segundos": 29})
        self.recusar("pausa.inicial_segundos", pausa={"inicial_segundos": 3, "maxima_segundos": 2})
        self.recusar("entradas[1].topico", entradas=[entrada, entrada])
        self.recusar("entradas[0].topico", saida={**base["saida"], "topico": entrada["topico"]})

    def test_36_mapa_e_campo_desconhecidos(self):
        entrada = configuracao()["entradas"][0]
        for valor in ({"$outra": 1}, {}, {"$caminho": "$.a"}, "texto solto", 5, {"$constante": 1, "x": "$.a"}):
            self.recusar("entradas[0].mapa.x", entradas=[{**entrada, "mapa": {"x": valor}}])
        self.recusar("mapa", entradas=[{**entrada, "mapa": {}}])
        self.recusar("extra", extra=1)
        self.recusar("leitura.outro", leitura={"outro": 1})

    def test_exemplo_da_espec_e_aceito(self):
        texto = (Path(__file__).resolve().parents[1] / "ESPEC.md").read_text(encoding="utf-8")
        exemplo = json.loads(texto.split("```json\n")[1].split("```")[0])
        self.assertEqual(self.carregar(exemplo)["idempotencia"]["reserva_segundos"], 60)

    def test_37_saude_url_padrao(self):
        self.assertEqual(self.carregar(configuracao())["destino"]["saude_url"], "http://127.0.0.1:2/saude")

    def test_C5_marca_de_ordem_de_bytes_e_acento(self):
        dados = configuracao()
        dados["entradas"][0]["mapa"]["x"] = {"$constante": "ação"}
        lida = self.carregar(dados, codificacao="utf-8-sig")
        self.assertEqual(lida["entradas"][0]["mapa"]["x"], {"$constante": "ação"})
