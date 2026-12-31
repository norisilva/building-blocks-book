resource "aws_sqs_queue" "dlq" {
  for_each = local.dlq_topics

  name                      = "${local.prefix}-${each.key}-dlq"
  message_retention_seconds = each.value.dlq_retention_seconds
  max_message_size          = var.max_message_size
  kms_master_key_id         = var.kms_master_key_id
  sqs_managed_sse_enabled   = local.effective_sse
  tags                      = local.merged_tags
}

resource "aws_sqs_queue" "subscription" {
  for_each = local.resolved_topics

  name                       = "${local.prefix}-${each.key}"
  visibility_timeout_seconds = each.value.visibility_timeout_seconds
  message_retention_seconds  = each.value.message_retention_seconds
  receive_wait_time_seconds  = each.value.receive_wait_time_seconds
  delay_seconds              = each.value.delay_seconds
  max_message_size           = var.max_message_size
  kms_master_key_id          = var.kms_master_key_id
  sqs_managed_sse_enabled    = local.effective_sse
  tags                       = local.merged_tags

  redrive_policy = jsonencode({
    deadLetterTargetArn = local.dlq_arns[each.key]
    maxReceiveCount     = each.value.max_receive_count
  })

  lifecycle {
    precondition {
      condition     = each.value.create_dlq != (each.value.dead_letter_target_arn != null)
      error_message = "Input topic ${each.key} needs exactly one dead-letter path: keep create_dlq = true, or set create_dlq = false together with input_topics[\"${each.key}\"].dead_letter_target_arn (an existing DLQ)."
    }

    precondition {
      condition     = length("${local.prefix}-${each.key}-dlq") <= 80
      error_message = "Queue name ${local.prefix}-${each.key}-dlq is longer than the 80 characters SQS allows. Shorten name_prefix, subscription_name or the input_topics key ${each.key}."
    }

    precondition {
      condition     = !each.value.create_dlq || each.value.dlq_retention_seconds >= each.value.message_retention_seconds
      error_message = "dlq_retention_seconds (${each.value.dlq_retention_seconds}) must be greater than or equal to message_retention_seconds (${each.value.message_retention_seconds}) for input topic ${each.key}; otherwise dead-lettered messages expire before they can be inspected."
    }
  }
}

resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  for_each = local.dlq_topics

  queue_url = aws_sqs_queue.dlq[each.key].id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.subscription[each.key].arn]
  })
}

data "aws_iam_policy_document" "sns_delivery" {
  for_each = local.resolved_topics

  statement {
    sid       = "AllowSnsTopicPublish"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.subscription[each.key].arn]

    principals {
      type        = "Service"
      identifiers = ["sns.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [each.value.topic_arn]
    }
  }
}

resource "aws_sqs_queue_policy" "sns_delivery" {
  for_each = local.resolved_topics

  queue_url = aws_sqs_queue.subscription[each.key].id
  policy    = data.aws_iam_policy_document.sns_delivery[each.key].json
}

resource "aws_sns_topic_subscription" "input" {
  for_each = local.resolved_topics

  topic_arn            = each.value.topic_arn
  protocol             = "sqs"
  endpoint             = aws_sqs_queue.subscription[each.key].arn
  raw_message_delivery = true
  filter_policy        = each.value.filter_policy
  filter_policy_scope  = each.value.filter_policy != null ? each.value.filter_policy_scope : null

  depends_on = [aws_sqs_queue_policy.sns_delivery]
}

data "aws_iam_policy_document" "block_access" {
  statement {
    sid = "ConsumeSubscriptionQueues"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:ChangeMessageVisibility",
      "sqs:GetQueueAttributes",
    ]
    resources = [for q in aws_sqs_queue.subscription : q.arn]
  }

  statement {
    sid       = "RejectToDeadLetterQueues"
    actions   = ["sqs:SendMessage"]
    resources = values(local.dlq_arns)
  }

  dynamic "statement" {
    for_each = length(var.output_topic_arns) > 0 ? [1] : []
    content {
      sid       = "PublishOutputTopics"
      actions   = ["sns:Publish"]
      resources = var.output_topic_arns
    }
  }

  dynamic "statement" {
    for_each = var.kms_master_key_id != null ? [var.kms_master_key_id] : []
    content {
      sid       = "UseQueueEncryptionKey"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
      resources = [statement.value]
    }
  }
}

resource "aws_iam_policy" "block_access" {
  count  = var.create_iam_policy ? 1 : 0
  name   = "${local.prefix}-access"
  path   = var.iam_policy_path
  policy = data.aws_iam_policy_document.block_access.json
  tags   = local.merged_tags
}

resource "aws_cloudwatch_metric_alarm" "dlq_visible" {
  for_each = local.effective_enable_alarms ? local.resolved_topics : {}

  alarm_name          = "${local.prefix}-${each.key}-dlq-messages"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  alarm_description   = "Triggers when dead-letter messages appear for ingestion topic ${each.key}."
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.alarm_actions
  tags                = local.merged_tags

  dimensions = {
    QueueName = local.dlq_names[each.key]
  }

  lifecycle {
    precondition {
      condition     = length(var.alarm_actions) > 0
      error_message = "alarm_actions must not be empty when alarms are enabled (enable_alarms = true or the production profile); an alarm that notifies nobody hides dead-lettered messages."
    }
  }
}
