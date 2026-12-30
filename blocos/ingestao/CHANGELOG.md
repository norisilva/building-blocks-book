# Mudanças

## 1.0.0

- Leitura de N tópicos, conversão por mapa declarativo, carimbo do evento canônico, entrega ao produto e publicação da resposta.
- Pausa com sonda quando uma dependência falha; `idempotencia` opcional.
- Lote lento devolve o que não cabe no prazo de visibilidade; assinatura perdida pelo transporte é recriada.
- Depois de uma falha temporária, lê o tópico dela uma mensagem por vez até confirmar alguma dele: uma mensagem ruim não leva as boas para as mortas. Os limites dessa proteção estão no README, em "Limites da pausa".
- Prazo da chamada HTTP que resposta em gotas não estica; corpo do produto que não pode ser republicado é falha temporária do produto.
- Exceção inesperada segue o caminho da falha temporária; recusa da `idempotencia` não é lida como indisponibilidade.
- `correlacao` e `subject` da origem só são copiados se forem texto.
- Produto mínimo em `exemplos/produto_minimo.py`, para repetir o exemplo do README.
- Contratos em `contrato/` e módulo Terraform das filas de assinatura.
