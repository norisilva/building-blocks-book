resource "aws_sqs_queue" "dlq" {
  count                     = var.create_dlq ? 1 : 0
  name                      = "${local.prefix}-dlq"
  message_retention_seconds = local.effective_dlq_ret
  kms_master_key_id         = var.kms_master_key_id
  sqs_managed_sse_enabled   = local.effective_sse
  tags                      = local.merged_tags
}

resource "aws_sqs_queue" "subscription" {
  name                       = local.prefix
  visibility_timeout_seconds = local.effective_visibility
  message_retention_seconds  = local.effective_retention
  receive_wait_time_seconds  = local.effective_wait
  kms_master_key_id          = var.kms_master_key_id
  sqs_managed_sse_enabled    = local.effective_sse
  tags                       = local.merged_tags

  redrive_policy = jsonencode({
    deadLetterTargetArn = local.dlq_arn
    maxReceiveCount     = local.effective_max_recv
  })

  lifecycle {
    precondition {
      condition     = var.create_dlq != (var.dead_letter_target_arn != null)
      error_message = "The queue needs exactly one dead-letter path: keep create_dlq = true, or set create_dlq = false together with dead_letter_target_arn (an existing DLQ)."
    }

    precondition {
      condition     = length("${local.prefix}-dlq") <= 80
      error_message = "Queue name ${local.prefix}-dlq is longer than the 80 characters SQS allows. Shorten name_prefix or subscription_name."
    }

    precondition {
      condition     = !var.create_dlq || local.effective_dlq_ret >= local.effective_retention
      error_message = "dlq_retention_seconds (${local.effective_dlq_ret}) must be greater than or equal to message_retention_seconds (${local.effective_retention}); otherwise dead-lettered messages expire before they can be inspected."
    }
  }
}

resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  count     = var.create_dlq ? 1 : 0
  queue_url = aws_sqs_queue.dlq[0].id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.subscription.arn]
  })
}

data "aws_iam_policy_document" "sns_delivery" {
  statement {
    sid       = "AllowSourceTopicDelivery"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.subscription.arn]

    principals {
      type        = "Service"
      identifiers = ["sns.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [var.source_topic_arn]
    }
  }
}

resource "aws_sqs_queue_policy" "sns_delivery" {
  queue_url = aws_sqs_queue.subscription.id
  policy    = data.aws_iam_policy_document.sns_delivery.json
}

resource "aws_sns_topic_subscription" "source" {
  topic_arn            = var.source_topic_arn
  protocol             = "sqs"
  endpoint             = aws_sqs_queue.subscription.arn
  raw_message_delivery = true
  filter_policy        = var.filter_policy

  depends_on = [aws_sqs_queue_policy.sns_delivery]
}

data "aws_iam_policy_document" "block_access" {
  statement {
    sid = "ConsumeSourceQueue"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:ChangeMessageVisibility",
      "sqs:GetQueueAttributes",
    ]
    resources = [aws_sqs_queue.subscription.arn]
  }

  statement {
    sid       = "PublishDispatchTopic"
    actions   = ["sns:Publish"]
    resources = [var.output_topic_arn]
  }

  statement {
    sid       = "RejectToDeadLetterQueue"
    actions   = ["sqs:SendMessage"]
    resources = [local.dlq_arn]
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
  policy = data.aws_iam_policy_document.block_access.json
  tags   = local.merged_tags
}

resource "aws_cloudwatch_metric_alarm" "dlq_visible" {
  count               = local.effective_alarms ? 1 : 0
  alarm_name          = "${local.prefix}-dlq-messages"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "ApproximateNumberOfMessagesVisible"
  namespace           = "AWS/SQS"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  alarm_description   = "Triggers when dead-letter messages appear in communication DLQ."
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.alarm_actions
  tags                = local.merged_tags

  dimensions = {
    QueueName = local.dlq_name
  }

  lifecycle {
    precondition {
      condition     = length(var.alarm_actions) > 0
      error_message = "alarm_actions must not be empty when alarms are enabled (enable_alarms = true or the production profile); an alarm that notifies nobody hides dead-lettered messages."
    }
  }
}
