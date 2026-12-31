output "queue_url" {
  description = "Subscription SQS queue URL."
  value       = aws_sqs_queue.subscription.url
}

output "queue_arn" {
  description = "Subscription SQS queue ARN."
  value       = aws_sqs_queue.subscription.arn
}

output "dlq_url" {
  description = "URL of the dead-letter queue: the created one, or the external one derived from dead_letter_target_arn (aws partition)."
  value       = local.dlq_url
}

output "dlq_arn" {
  description = "ARN of the dead-letter queue, created or external."
  value       = local.dlq_arn
}

output "iam_policy_arn" {
  description = "Least-privilege IAM policy ARN when create_iam_policy is true."
  value       = var.create_iam_policy ? aws_iam_policy.block_access[0].arn : null
}

output "block_transport_config" {
  description = "Ready-to-use transport section of the block runtime config. Keys are the SNS topic names unless runtime_topic_names maps them. One runtime topic name stands for one target topic ARN."
  value       = local.transport_config

  precondition {
    condition     = length(local.ambiguous_publish_topics) == 0
    error_message = "target_topic_arns gives more than one ARN to the same runtime topic name (${join("; ", [for topic, arns in local.ambiguous_publish_topics : "${topic}: ${join(", ", arns)}"])}). The block runtime config holds one ARN per topic name. Keep one ARN per topic name in target_topic_arns, or fix the runtime_topic_names entries that map two SNS topics to the same name."
  }
}
