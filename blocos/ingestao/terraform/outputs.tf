output "filas" {
  description = "Endereco da fila de assinatura de cada topico."
  value       = { for nome, fila in aws_sqs_queue.assinatura : nome => fila.url }
}

output "filas_de_mortas" {
  description = "Endereco da fila de mensagens mortas de cada topico."
  value       = { for nome, fila in aws_sqs_queue.mortas : nome => fila.url }
}

output "identificador_da_politica" {
  description = "Identificador da politica a anexar a identidade do bloco."
  value       = aws_iam_policy.leitura.arn
}
