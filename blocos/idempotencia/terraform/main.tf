# Substitui o arquivo SQLite fora do modo local. Nenhuma linha do bloco usa esta tabela.
resource "aws_dynamodb_table" "chaves" {
  name         = var.nome_da_tabela
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "chave"
  tags         = var.rotulos

  attribute {
    name = "chave"
    type = "S"
  }

  # A remocao nativa atrasa: quem le precisa comparar expira_em com o relogio.
  ttl {
    attribute_name = "expira_em"
    enabled        = true
  }
}

# Leitura e escrita condicional de um item por vez. Varredura e administracao ficam de fora.
data "aws_iam_policy_document" "acesso" {
  statement {
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
    ]
    resources = [aws_dynamodb_table.chaves.arn]
  }
}

resource "aws_iam_policy" "acesso" {
  name   = "${var.nome_da_tabela}-acesso"
  policy = data.aws_iam_policy_document.acesso.json
  tags   = var.rotulos
}
