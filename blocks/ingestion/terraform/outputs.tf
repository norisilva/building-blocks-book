output "queue_urls" {
  description = "Map of input topic short names to SQS subscription queue URLs."
  value       = { for k, q in aws_sqs_queue.subscription : k => q.url }
}

output "queue_arns" {
  description = "Map of input topic short names to SQS subscription queue ARNs."
  value       = { for k, q in aws_sqs_queue.subscription : k => q.arn }
}

output "dlq_urls" {
  description = "Map of input topic short names to DLQ URLs: created queues, or external ones derived from dead_letter_target_arn (aws partition)."
  value       = local.dlq_urls
}

output "dlq_arns" {
  description = "Map of input topic short names to DLQ ARNs, created or external."
  value       = local.dlq_arns
}

output "iam_policy_arn" {
  description = "Least-privilege IAM policy ARN when create_iam_policy is true."
  value       = var.create_iam_policy ? aws_iam_policy.block_access[0].arn : null
}

output "block_transport_config" {
  description = "Ready-to-use transport section of the block runtime config. Keys are the SNS topic names unless runtime_topic_names maps them. One runtime topic name stands for one queue and one output topic ARN."
  value       = local.transport_config

  precondition {
    condition     = length(local.ambiguous_input_topics) == 0
    error_message = "input_topics gives more than one queue to the same runtime topic name (${join("; ", [for topic, keys in local.ambiguous_input_topics : "${topic}: input_topics keys ${join(", ", keys)}"])}). The block runtime config holds one queue per topic name and runtime_topic_names is keyed by SNS topic name, so it cannot tell these apart. Keep one input_topics entry per SNS topic in this module and declare the other queues in a separate module instance with its own subscription_name."
  }

  precondition {
    condition     = length(local.ambiguous_output_topics) == 0
    error_message = "output_topic_arns gives more than one ARN to the same runtime topic name (${join("; ", [for topic, arns in local.ambiguous_output_topics : "${topic}: ${join(", ", arns)}"])}). The block runtime config holds one ARN per topic name. Keep one ARN per topic name in output_topic_arns, or fix the runtime_topic_names entries that map two SNS topics to the same name."
  }
}
