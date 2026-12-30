"""Configuração e eventos usados pelos testes."""


def configuracao(transporte="http://127.0.0.1:1", produto="http://127.0.0.1:2", idempotencia=None):
    dados = {
        "assinatura": "produto-exemplo",
        "transporte": {"url": transporte},
        "entradas": [
            {
                "topico": "pedidos.canal-a",
                "tipo": "exemplo.analise.solicitada.v1",
                "assunto": "$.pedido.id",
                "mapa": {
                    "identificador": "$.pedido.id",
                    "valor_centavos": "$.pedido.valor",
                    "canal_origem": {"$constante": "canal-a"},
                },
            },
            {
                "topico": "pedidos.canal-b",
                "tipo": "exemplo.analise.solicitada.v1",
                "mapa": {
                    "identificador": "$.numero",
                    "valor_centavos": "$.centavos",
                    "canal_origem": {"$constante": "canal-b"},
                },
            },
        ],
        "destino": {"url": produto + "/v1/eventos", "tempo_limite_segundos": 0.5},
        "saida": {"topico": "analises.decididas", "tipo": "exemplo.analise.decidida.v1"},
        "leitura": {"espera_segundos": 0.02},
        "pausa": {"inicial_segundos": 0.1, "maxima_segundos": 0.4},
    }
    if idempotencia:
        dados["idempotencia"] = {"url": idempotencia, "tempo_limite_segundos": 0.5}
    return dados


def evento_a(identificador="a-778", **extras):
    return {
        "specversion": "1.0",
        "id": identificador,
        "source": "urn:sistema:canal-a",
        "type": "exemplo.pedido.criado.v1",
        "data": {"pedido": {"id": "pedido-0001", "valor": 12500}},
        **extras,
    }


def evento_b():
    return {**evento_a("b-1"), "source": "urn:sistema:canal-b", "data": {"numero": "pedido-0002", "centavos": 900}}
