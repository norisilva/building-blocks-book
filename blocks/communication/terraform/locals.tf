locals {
  profile_defaults = {
    dev = {
      visibility_timeout_seconds = 30
      max_receive_count          = 5
      message_retention_seconds  = 86400
      dlq_retention_seconds      = 345600
      receive_wait_time_seconds  = 5
      sqs_managed_sse_enabled    = null
      enable_alarms              = false
    }
    standard = {
      visibility_timeout_seconds = 30
      max_receive_count          = 5
      message_retention_seconds  = 345600
      dlq_retention_seconds      = 1209600
      receive_wait_time_seconds  = 10
      sqs_managed_sse_enabled    = true
      enable_alarms              = false
    }
    production = {
      visibility_timeout_seconds = 60
      max_receive_count          = 5
      message_retention_seconds  = 604800
      dlq_retention_seconds      = 1209600
      receive_wait_time_seconds  = 20
      sqs_managed_sse_enabled    = true
      enable_alarms              = true
    }
  }

  preset = local.profile_defaults[var.profile]
  prefix = var.name_prefix != "" ? "${var.name_prefix}-${var.subscription_name}" : var.subscription_name

  effective_visibility = coalesce(var.visibility_timeout_seconds, local.preset.visibility_timeout_seconds)
  effective_max_recv   = coalesce(var.max_receive_count, local.preset.max_receive_count)
  effective_retention  = coalesce(var.message_retention_seconds, local.preset.message_retention_seconds)
  effective_dlq_ret    = coalesce(var.dlq_retention_seconds, local.preset.dlq_retention_seconds)
  effective_wait       = coalesce(var.receive_wait_time_seconds, local.preset.receive_wait_time_seconds)
  effective_sse        = var.kms_master_key_id != null ? null : (var.sqs_managed_sse_enabled != null ? var.sqs_managed_sse_enabled : local.preset.sqs_managed_sse_enabled)
  effective_alarms     = coalesce(var.enable_alarms, local.preset.enable_alarms)

  external_dlq_arn = var.dead_letter_target_arn != null ? var.dead_letter_target_arn : ""
  dlq_arn          = var.create_dlq ? aws_sqs_queue.dlq[0].arn : local.external_dlq_arn
  dlq_name         = var.create_dlq ? aws_sqs_queue.dlq[0].name : element(split(":", local.external_dlq_arn), 5)

  merged_tags = merge(
    {
      ManagedBy     = "terraform"
      BuildingBlock = "communication"
      Subscription  = var.subscription_name
      Profile       = var.profile
    },
    var.tags
  )
}

# Runtime view of the provisioned resources (see the block_transport_config output).
locals {
  publish_topic_arns = [var.output_topic_arn]

  external_dlq_parts = split(":", local.external_dlq_arn)
  external_dlq_url   = var.create_dlq ? "" : "https://sqs.${element(local.external_dlq_parts, 3)}.amazonaws.com/${element(local.external_dlq_parts, 4)}/${element(local.external_dlq_parts, 5)}"
  dlq_url            = var.create_dlq ? aws_sqs_queue.dlq[0].url : local.external_dlq_url

  source_sns_name      = element(split(":", var.source_topic_arn), 5)
  source_runtime_topic = lookup(var.runtime_topic_names, local.source_sns_name, local.source_sns_name)

  transport_config = {
    backend    = "aws_sqs_sns"
    aws_region = element(split(":", aws_sqs_queue.subscription.arn), 3)
    queue_urls = { (local.source_runtime_topic) = aws_sqs_queue.subscription.url }
    dlq_urls   = { (local.source_runtime_topic) = local.dlq_url }
    topic_arns = {
      for arn in local.publish_topic_arns :
      lookup(var.runtime_topic_names, element(split(":", arn), 5), element(split(":", arn), 5)) => arn
    }
  }
}
