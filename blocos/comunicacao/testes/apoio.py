"""Pasta de modelos, configuração e evento usados pelos testes."""

import json
from pathlib import Path


def evento(**mudancas):
    base = {
        "specversion": "1.0",
        "id": "dde4ab37-1000-5804-8f09-54bc21b380cb",
        "source": "urn:bloco:ingestao:produto-exemplo",
        "type": "exemplo.analise.decidida.v1",
        "subject": "pedido-0001",
        "correlacao": "c-1",
        "traceparent": "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01",
        "duplicidadeverificada": False,
        "recebidoem": "2030-01-15T12:00:00Z",
        "entregas": 1,
        "data": {
            "identificador": "pedido-0001",
            "decisao": "recusado",
            "contato": {"telefone": "+000000001", "email": "pessoa@example.com"},
        },
    }
    return {**base, **mudancas}


def gravar_modelo(pasta, nome, textos, versao="1.2.0", canais=None):
    destino = Path(pasta, "modelos", nome)
    destino.mkdir(parents=True, exist_ok=True)
    descricao = {"versao": versao, "canais": canais or list(textos)}
    Path(destino, "modelo.json").write_text(json.dumps(descricao), encoding="utf-8")
    for canal, texto in textos.items():
        Path(destino, f"{canal}.txt").write_bytes(texto.encode("utf-8"))


def montar_pasta(pasta, url="http://127.0.0.1:1", **mudancas):
    """Grava modelos e configuração válidos e devolve o caminho da configuração."""
    gravar_modelo(pasta, "analise-recusada", {
        "sms": "Análise {{$.identificador}} não aprovada.\n",
        "email": "Assunto: Análise {{ $.identificador }}\n\nOlá.\nNão foi aprovada.\n",
    })
    gravar_modelo(pasta, "analise-aceita", {"email": "Assunto: Aceita\n\nAceita.\n"})
    config = {
        "assinatura": "comunicacao-exemplo",
        "transporte": {"url": url},
        "origem": {"topico": "analises.decididas"},
        "saida": {"topico": "comunicacoes.envios", "tipo": "exemplo.comunicacao.solicitada.v1"},
        "modelos_dir": "modelos",
        "destinatarios": {"sms": "$.contato.telefone", "email": "$.contato.email"},
        "regras": [
            {"quando": {"caminho": "$.decisao", "igual": "recusado"},
             "modelo": "analise-recusada", "canais": ["sms", "email"]},
            {"quando": {"caminho": "$.decisao", "igual": "aceito"},
             "modelo": "analise-aceita", "canais": ["email"]},
        ],
        "leitura": {"espera_segundos": 0},
        "pausa": {"inicial_segundos": 0.1, "maxima_segundos": 0.3},
        **mudancas,
    }
    config = {chave: valor for chave, valor in config.items() if valor is not None}
    caminho = Path(pasta, "configuracao.json")
    caminho.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8-sig")
    return caminho
