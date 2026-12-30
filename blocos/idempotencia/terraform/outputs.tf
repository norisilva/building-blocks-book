output "nome_da_tabela" {
  description = "Nome da tabela de chaves."
  value       = aws_dynamodb_table.chaves.name
}

output "identificador_da_tabela" {
  description = "Identificador da tabela de chaves."
  value       = aws_dynamodb_table.chaves.arn
}

output "identificador_da_politica" {
  description = "Identificador da politica a anexar a identidade do bloco."
  value       = aws_iam_policy.acesso.arn
}
