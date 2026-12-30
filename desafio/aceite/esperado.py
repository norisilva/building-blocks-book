"""O resultado de cada pedido de desafio/exemplos/, escrito à mão a partir de desafio/REGRAS.md.

A tabela não calcula a regra: se calculasse, repetiria o erro que deveria pegar.
"""
from typing import NamedTuple

LIMITE, ZERADO, GERAL, CANAL = (
    "dentro do limite", "valor zerado", "valor acima do limite", "valor acima do limite do canal",
)


class Pedido(NamedTuple):
    origem_id: str
    identificador: str
    canal: str
    valor: int
    email: str | None
    telefone: str | None
    decisao: str
    motivo: str

    def solicitado(self):
        """O pedido no formato do domínio, como chega a decidir."""
        return {"identificador": self.identificador, "valor_centavos": self.valor, "canal_origem": self.canal,
                "contato": {"email": self.email, "telefone": self.telefone}}

    def envios(self):
        """Pares de canal e destinatário que a regra de comunicação prevê."""
        curto = "whatsapp" if self.decisao == "aceito" else "sms"
        return [(canal, destino) for canal, destino in ((curto, self.telefone), ("email", self.email)) if destino]


PEDIDOS = {pedido.identificador: pedido for pedido in (
    Pedido("a-0001", "pedido-a-001", "canal-a", 12500, "pessoa-a1@example.com", "+0000000101", "aceito", LIMITE),
    Pedido("a-0002", "pedido-a-002", "canal-a", 100000, "pessoa-a2@example.com", None, "aceito", LIMITE),
    Pedido("a-0003", "pedido-a-003", "canal-a", 0, None, "+0000000103", "recusado", ZERADO),
    Pedido("a-0004", "pedido-a-004", "canal-a", 100001, "pessoa-a4@example.com", "+0000000104", "recusado", GERAL),
    Pedido("b-0001", "pedido-b-001", "canal-b", 50001, "pessoa-b1@example.com", None, "aceito", LIMITE),
    Pedido("b-0002", "pedido-b-002", "canal-b", 100000, None, "+0000000202", "aceito", LIMITE),
    Pedido("b-0003", "pedido-b-003", "canal-b", 0, "pessoa-b3@example.com", "+0000000203", "recusado", ZERADO),
    Pedido("b-0004", "pedido-b-004", "canal-b", 100001, "pessoa-b4@example.com", None, "recusado", GERAL),
    Pedido("b-0005", "pedido-b-005", "canal-b", 30000, "pessoa-b5@example.com", "+0000000205", "aceito", LIMITE),
    Pedido("c-0001", "pedido-c-001", "canal-c", 50000, "pessoa-c1@example.com", "+0000000301", "aceito", LIMITE),
    Pedido("c-0002", "pedido-c-002", "canal-c", 50001, "pessoa-c2@example.com", None, "recusado", CANAL),
    Pedido("c-0003", "pedido-c-003", "canal-c", 100000, None, "+0000000303", "recusado", CANAL),
    Pedido("c-0004", "pedido-c-004", "canal-c", 100001, "pessoa-c4@example.com", "+0000000304", "recusado", GERAL),
    Pedido("c-0005", "pedido-c-005", "canal-c", 0, "pessoa-c5@example.com", None, "recusado", ZERADO),
    Pedido("c-0006", "pedido-c-006", "canal-c", 20000, None, "+0000000306", "aceito", LIMITE),
)}
# b-0006 vem sem valor: não chega a decidir. a-0001 é publicado duas vezes: a segunda é descartada.
SEM_CAMPO = "b-0006"
REPETIDOS = 1
