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

  effective_sse           = var.kms_master_key_id != null ? null : (var.sqs_managed_sse_enabled != null ? var.sqs_managed_sse_enabled : local.preset.sqs_managed_sse_enabled)
  effective_enable_alarms = coalesce(var.enable_alarms, local.preset.enable_alarms)

  resolved_topics = {
    for key, cfg in var.input_topics : key => {
      topic_arn                  = cfg.topic_arn
      visibility_timeout_seconds = coalesce(cfg.visibility_timeout_seconds, var.visibility_timeout_seconds, local.preset.visibility_timeout_seconds)
      max_receive_count          = coalesce(cfg.max_receive_count, var.max_receive_count, local.preset.max_receive_count)
      message_retention_seconds  = coalesce(cfg.message_retention_seconds, var.message_retention_seconds, local.preset.message_retention_seconds)
      dlq_retention_seconds      = coalesce(cfg.dlq_retention_seconds, var.dlq_retention_seconds, local.preset.dlq_retention_seconds)
      receive_wait_time_seconds  = coalesce(cfg.receive_wait_time_seconds, var.receive_wait_time_seconds, local.preset.receive_wait_time_seconds)
      delay_seconds              = coalesce(cfg.delay_seconds, var.delay_seconds)
      create_dlq                 = coalesce(cfg.create_dlq, var.create_dlq)
      dead_letter_target_arn     = cfg.dead_letter_target_arn
      filter_policy              = cfg.filter_policy
      filter_policy_scope        = coalesce(cfg.filter_policy_scope, "MessageAttributes")
    }
  }

  dlq_topics = { for key, cfg in local.resolved_topics : key => cfg if cfg.create_dlq }

  external_dlq_arns = { for key, cfg in local.resolved_topics : key => cfg.dead_letter_target_arn != null ? cfg.dead_letter_target_arn : "" }
  dlq_arns          = { for key, cfg in local.resolved_topics : key => cfg.create_dlq ? aws_sqs_queue.dlq[key].arn : local.external_dlq_arns[key] }
  dlq_names         = { for key, cfg in local.resolved_topics : key => cfg.create_dlq ? aws_sqs_queue.dlq[key].name : element(split(":", local.external_dlq_arns[key]), 5) }

  merged_tags = merge(
    {
      ManagedBy     = "terraform"
      BuildingBlock = "ingestion"
      Subscription  = var.subscription_name
      Profile       = var.profile
    },
    var.tags
  )
}

# Runtime view of the provisioned resources (see the block_transport_config output).
locals {
  external_dlq_urls = {
    for key, arn in local.external_dlq_arns :
    key => "https://sqs.${element(split(":", arn), 3)}.amazonaws.com/${element(split(":", arn), 4)}/${element(split(":", arn), 5)}"
    if arn != ""
  }
  dlq_urls = { for key, cfg in local.resolved_topics : key => cfg.create_dlq ? aws_sqs_queue.dlq[key].url : lookup(local.external_dlq_urls, key, "") }

  input_sns_names = { for key, cfg in local.resolved_topics : key => element(split(":", cfg.topic_arn), 5) }
  input_runtime_topics = {
    for key, name in local.input_sns_names : key => lookup(var.runtime_topic_names, name, name)
  }

  # The runtime config holds one queue and one ARN per topic name. Grouping keeps these
  # locals total; the block_transport_config output rejects any group larger than one.
  input_keys_by_runtime_topic = { for key, topic in local.input_runtime_topics : topic => key... }
  output_arns_by_runtime_topic = {
    for arn in distinct(var.output_topic_arns) :
    lookup(var.runtime_topic_names, element(split(":", arn), 5), element(split(":", arn), 5)) => arn...
  }
  ambiguous_input_topics  = { for topic, keys in local.input_keys_by_runtime_topic : topic => keys if length(keys) > 1 }
  ambiguous_output_topics = { for topic, arns in local.output_arns_by_runtime_topic : topic => arns if length(arns) > 1 }

  transport_config = {
    backend    = "aws_sqs_sns"
    aws_region = one(distinct([for q in aws_sqs_queue.subscription : element(split(":", q.arn), 3)]))
    queue_urls = { for topic, keys in local.input_keys_by_runtime_topic : topic => aws_sqs_queue.subscription[keys[0]].url }
    dlq_urls   = { for topic, keys in local.input_keys_by_runtime_topic : topic => local.dlq_urls[keys[0]] }
    topic_arns = { for topic, arns in local.output_arns_by_runtime_topic : topic => arns[0] }
  }
}
