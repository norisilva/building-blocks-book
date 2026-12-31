output "table_name" {
  description = "Created DynamoDB table name."
  value       = aws_dynamodb_table.keys.name
}

output "table_arn" {
  description = "Created DynamoDB table ARN."
  value       = aws_dynamodb_table.keys.arn
}

output "iam_policy_arn" {
  description = "Least-privilege IAM policy ARN when create_iam_policy is true."
  value       = var.create_iam_policy ? aws_iam_policy.access[0].arn : null
}

output "block_storage_config" {
  description = "Ready-to-use storage block configuration snippet for idempotency."
  value = {
    backend                     = "dynamodb"
    dynamodb_table_name         = aws_dynamodb_table.keys.name
    dynamodb_region             = element(split(":", aws_dynamodb_table.keys.arn), 3)
    dynamodb_hash_key_name      = var.hash_key_name
    dynamodb_ttl_attribute_name = var.ttl_attribute_name
  }
}
