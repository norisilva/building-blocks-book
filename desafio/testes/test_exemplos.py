"""Os exemplos e as configurações seguem os contratos do repositório e cobrem as regras do desafio."""
import json
import re
import unittest
from pathlib import Path

DESAFIO = Path(__file__).resolve().parents[1]
RAIZ = DESAFIO.parent
CONFIGURACAO = DESAFIO / "esqueleto" / "configuracao"
EVENTOS = RAIZ / "docs" / "eventos"
CANAIS = ("canal-a", "canal-b", "canal-c")
CAMPO_DO_MODELO = re.compile(r"\{\{\s*([$@][^}\s]*)\s*\}\}")
TIPOS = {
    "object": dict, "array": list, "string": str, "integer": int,
    "number": (int, float), "boolean": bool, "null": type(None),
}
# Não restringem o valor, ou são tratadas junto de outra palavra.
SEM_CONFERENCIA = {"$schema", "$id", "$defs", "title", "description", "default", "format", "properties"}


def ler_json(caminho):
    return json.loads(caminho.read_text(encoding="utf-8"))


def exemplos(canal):
    return ler_json(DESAFIO / "exemplos" / f"pedidos-{canal}.json")


def e_do_tipo(valor, tipo):
    # Para o Python, booleano é inteiro; para o JSON, não.
    return isinstance(valor, TIPOS[tipo]) and (tipo == "boolean" or not isinstance(valor, bool))


def erros(valor, esquema, documento, onde="raiz"):
    """Confere o subconjunto de JSON Schema que o repositório usa. Palavra desconhecida é falha do teste."""
    def filho(item, regra, nome):
        return erros(item, regra, documento, f"{onde}.{nome}")

    def referencia(alvo):
        destino = documento
        for parte in alvo.removeprefix("#/").split("/"):
            destino = destino[parte]
        return erros(valor, destino, documento, onde)

    def adicionais(regra):
        extras = [chave for chave in valor if chave not in esquema.get("properties", {})]
        if regra is False:
            return [f"{onde}.{chave}: campo desconhecido" for chave in extras]
        return [erro for chave in extras for erro in filho(valor[chave], regra, chave)]

    objeto, texto, lista = (isinstance(valor, tipo) for tipo in (dict, str, list))
    numero = e_do_tipo(valor, "number")
    # Cada palavra diz a que tipo se aplica e como se confere: devolve erros, ou verdadeiro se passou.
    conferencias = {
        "$ref": (True, referencia),
        "type": (True, lambda r: any(e_do_tipo(valor, t) for t in ([r] if isinstance(r, str) else r))),
        "enum": (True, lambda r: valor in r),
        "const": (True, lambda r: valor == r),
        "oneOf": (True, lambda r: sum(not erros(valor, opcao, documento, onde) for opcao in r) == 1),
        "required": (objeto, lambda r: [f"{onde}.{chave}: ausente" for chave in r if chave not in valor]),
        "minProperties": (objeto, lambda r: len(valor) >= r),
        "additionalProperties": (objeto, adicionais),
        "propertyNames": (objeto, lambda r: [e for chave in valor for e in filho(chave, r, chave)]),
        "pattern": (texto, lambda r: re.search(r, valor) is not None),
        "minLength": (texto, lambda r: len(valor) >= r),
        "maxLength": (texto, lambda r: len(valor) <= r),
        "minimum": (numero, lambda r: valor >= r),
        "maximum": (numero, lambda r: valor <= r),
        "exclusiveMinimum": (numero, lambda r: valor > r),
        "minItems": (lista, lambda r: len(valor) >= r),
        "uniqueItems": (lista, lambda r: not r or all(item not in valor[:i] for i, item in enumerate(valor))),
        "items": (lista, lambda r: [e for i, item in enumerate(valor) for e in filho(item, r, i)]),
    }
    achados = []
    for palavra, regra in esquema.items():
        if palavra in SEM_CONFERENCIA:
            continue
        aplica, conferir = conferencias[palavra]
        resultado = conferir(regra) if aplica else True
        if isinstance(resultado, list):
            achados += resultado
        elif not resultado:
            achados.append(f"{onde}: não cumpre {palavra}")
    if objeto:
        for chave, regra in esquema.get("properties", {}).items():
            if chave in valor:
                achados += filho(valor[chave], regra, chave)
    return achados


def buscar(caminho, evento):
    raiz, *chaves = caminho.split(".")
    valor = evento["data"] if raiz == "$" else evento
    for chave in chaves:
        valor = valor[chave]
    return valor


def converter(forma, evento):
    """O mapa como a ESPEC da ingestao o define, escrito aqui para não importar código de bloco."""
    if isinstance(forma, str):
        return buscar(forma, evento)
    if "$constante" in forma:
        return forma["$constante"]
    if "$caminho" in forma:
        try:
            return buscar(forma["$caminho"], evento)
        except KeyError:
            return forma["$padrao"]
    return {campo: converter(valor, evento) for campo, valor in forma.items()}


def entrada_do(canal):
    entradas = ler_json(CONFIGURACAO / "ingestao.json")["entradas"]
    return next(entrada for entrada in entradas if entrada["topico"] == f"pedidos.{canal}")


def pedidos(canal):
    """Os pedidos que o mapa converte e os identificadores dos eventos que ele recusa."""
    convertidos, recusados = [], []
    mapa = entrada_do(canal)["mapa"]
    for evento in exemplos(canal):
        try:
            convertidos.append(converter(mapa, evento))
        except KeyError:
            recusados.append(evento["id"])
    return convertidos, recusados


class TestConferidor(unittest.TestCase):
    def test_aponta_o_que_foge_do_esquema(self):
        esquema = ler_json(EVENTOS / "exemplo.analise.solicitada.v1.schema.json")
        valido = {
            "identificador": "x", "valor_centavos": 1, "canal_origem": "canal-a",
            "contato": {"email": None, "telefone": None},
        }
        self.assertEqual(erros(valido, esquema, esquema), [])
        for troca in ({"valor_centavos": -1}, {"valor_centavos": True}, {"valor_centavos": "1"},
                      {"identificador": ""}, {"contato": {"email": None}}, {"extra": 1}):
            with self.subTest(troca=troca):
                self.assertEqual(len(erros(valido | troca, esquema, esquema)), 1)


class TestConfiguracao(unittest.TestCase):
    def test_cada_configuracao_segue_o_esquema_do_bloco(self):
        for bloco in ("ingestao", "distribuidor", "comunicacao"):
            with self.subTest(bloco=bloco):
                esquema = ler_json(RAIZ / "blocos" / bloco / "contrato" / "configuracao.schema.json")
                self.assertEqual(erros(ler_json(CONFIGURACAO / f"{bloco}.json"), esquema, esquema), [])

    def test_as_saidas_leem_o_topico_em_que_a_ingestao_publica(self):
        publicado = ler_json(CONFIGURACAO / "ingestao.json")["saida"]["topico"]
        for bloco in ("distribuidor", "comunicacao"):
            with self.subTest(bloco=bloco):
                self.assertEqual(ler_json(CONFIGURACAO / f"{bloco}.json")["origem"]["topico"], publicado)

    def test_nenhum_destino_recebe_o_contato(self):
        for destino in ler_json(CONFIGURACAO / "distribuidor.json")["destinos"]:
            with self.subTest(destino=destino["nome"]):
                self.assertNotIn("$.contato", json.dumps(destino["mapa"]))

    def test_so_o_contabil_depende_de_a_decisao_ser_aceita(self):
        destinos = ler_json(CONFIGURACAO / "distribuidor.json")["destinos"]
        self.assertEqual(
            {destino["nome"]: destino.get("quando") for destino in destinos},
            {"contabil": {"caminho": "$.decisao", "igual": "aceito"}, "analitico": None},
        )


class TestModelos(unittest.TestCase):
    def setUp(self):
        self.config = ler_json(CONFIGURACAO / "comunicacao.json")
        self.modelos = CONFIGURACAO / self.config["modelos_dir"]

    def test_ha_uma_regra_por_decisao_com_mais_de_um_canal(self):
        self.assertEqual({regra["quando"]["igual"] for regra in self.config["regras"]}, {"aceito", "recusado"})
        for regra in self.config["regras"]:
            with self.subTest(modelo=regra["modelo"]):
                self.assertGreater(len(regra["canais"]), 1)

    def test_cada_modelo_segue_o_esquema_e_tem_os_canais_da_regra(self):
        esquema = ler_json(RAIZ / "blocos" / "comunicacao" / "contrato" / "configuracao.schema.json")
        for regra in self.config["regras"]:
            with self.subTest(modelo=regra["modelo"]):
                descricao = ler_json(self.modelos / regra["modelo"] / "modelo.json")
                self.assertEqual(erros(descricao, esquema["$defs"]["modelo_json"], esquema), [])
                self.assertLessEqual(set(regra["canais"]), set(descricao["canais"]))

    def test_cada_texto_e_preenchido_com_a_decisao_e_cabe_no_sms(self):
        # O motivo mais longo de REGRAS.md.
        evento = {"data": {"identificador": "pedido-a-001", "motivo": "valor acima do limite do canal"}}
        for regra in self.config["regras"]:
            for canal in regra["canais"]:
                with self.subTest(modelo=regra["modelo"], canal=canal):
                    texto = (self.modelos / regra["modelo"] / f"{canal}.txt").read_text(encoding="utf-8")
                    preenchido = CAMPO_DO_MODELO.sub(lambda campo: str(buscar(campo[1], evento)), texto)
                    self.assertIn("pedido-a-001", preenchido)
                    self.assertNotIn("{{", preenchido)
                    if canal == "sms":
                        self.assertLessEqual(len(preenchido.rstrip("\n")), self.config["limites"]["sms_caracteres"])
                    if canal == "email":
                        self.assertRegex(preenchido, r"\AAssunto: .+\n\n")


class TestExemplos(unittest.TestCase):
    def test_todo_exemplo_usa_o_envelope_que_a_ingestao_le(self):
        contrato = ler_json(RAIZ / "blocos" / "ingestao" / "contrato" / "asyncapi.json")
        for canal in CANAIS:
            for evento in exemplos(canal):
                with self.subTest(canal=canal, id=evento["id"]):
                    self.assertEqual(erros(evento, contrato["components"]["schemas"]["Evento"], contrato), [])
                    self.assertEqual(evento["type"], f"exemplo.{canal}.pedido.recebido.v1")

    def test_cada_formato_de_origem_vira_o_pedido_do_dominio(self):
        esquema = ler_json(EVENTOS / "exemplo.analise.solicitada.v1.schema.json")
        for canal in CANAIS:
            for pedido in pedidos(canal)[0]:
                with self.subTest(pedido=pedido["identificador"]):
                    self.assertEqual(erros(pedido, esquema, esquema), [])
                    self.assertEqual(pedido["canal_origem"], canal)

    def test_o_assunto_e_o_identificador_do_pedido(self):
        for canal in CANAIS:
            with self.subTest(canal=canal):
                entrada = entrada_do(canal)
                self.assertEqual(entrada["assunto"], entrada["mapa"]["identificador"])

    def test_os_tres_formatos_sao_diferentes(self):
        self.assertEqual(len({frozenset(exemplos(canal)[0]["data"]) for canal in CANAIS}), 3)

    def test_os_valores_cobrem_cada_regra_e_o_limite_dela(self):
        minimos = {
            "canal-a": {0, 100000, 100001},
            "canal-b": {0, 50001, 100000, 100001},
            "canal-c": {0, 50000, 50001, 100000, 100001},
        }
        for canal, minimo in minimos.items():
            with self.subTest(canal=canal):
                self.assertLessEqual(minimo, {pedido["valor_centavos"] for pedido in pedidos(canal)[0]})

    def test_cada_canal_tem_contato_so_com_email_so_com_telefone_e_com_os_dois(self):
        for canal in CANAIS:
            with self.subTest(canal=canal):
                formas = {
                    tuple(campo for campo in ("email", "telefone") if pedido["contato"][campo])
                    for pedido in pedidos(canal)[0]
                }
                self.assertEqual(formas, {("email",), ("telefone",), ("email", "telefone")})

    def test_um_so_pedido_nao_tem_campo_obrigatorio(self):
        self.assertEqual({canal: pedidos(canal)[1] for canal in CANAIS},
                         {"canal-a": [], "canal-b": ["b-0006"], "canal-c": []})

    def test_um_so_evento_se_repete_e_e_identico(self):
        eventos = [evento for canal in CANAIS for evento in exemplos(canal)]
        repetidos = [evento for i, evento in enumerate(eventos) if evento in eventos[:i]]
        self.assertEqual([evento["id"] for evento in repetidos], ["a-0001"])
        self.assertEqual(len({(evento["source"], evento["id"]) for evento in eventos}), len(eventos) - 1)

    def test_cada_pedido_tem_identificador_proprio(self):
        convertidos = [pedido for canal in CANAIS for pedido in pedidos(canal)[0]]
        self.assertEqual(len({pedido["identificador"] for pedido in convertidos}), len(convertidos) - 1)


if __name__ == "__main__":
    unittest.main()
