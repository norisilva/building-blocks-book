resource "aws_dynamodb_table" "keys" {
  name                        = local.effective_table_name
  billing_mode                = local.effective_billing_mode
  read_capacity               = local.effective_billing_mode == "PROVISIONED" ? var.read_capacity : null
  write_capacity              = local.effective_billing_mode == "PROVISIONED" ? var.write_capacity : null
  table_class                 = local.effective_table_class
  hash_key                    = var.hash_key_name
  deletion_protection_enabled = local.effective_deletion_protection
  stream_enabled              = local.effective_stream_enabled
  stream_view_type            = local.effective_stream_enabled ? var.stream_view_type : null
  tags                        = local.merged_tags

  attribute {
    name = var.hash_key_name
    type = "S"
  }

  ttl {
    attribute_name = var.ttl_attribute_name
    enabled        = var.ttl_enabled
  }

  point_in_time_recovery {
    enabled = local.effective_pitr
  }

  dynamic "server_side_encryption" {
    for_each = local.effective_encryption ? [1] : []
    content {
      enabled     = true
      kms_key_arn = var.kms_key_arn
    }
  }

  lifecycle {
    precondition {
      condition     = var.kms_key_arn == null || local.effective_encryption
      error_message = "kms_key_arn is set but server-side encryption is off. Set encryption_enabled = true or use a profile that enables encryption (standard, production)."
    }

    precondition {
      condition     = length(local.effective_table_name) <= 255
      error_message = "Table name ${local.effective_table_name} is longer than the 255 characters DynamoDB allows. Shorten name_prefix or table_name."
    }

    precondition {
      condition     = !var.ttl_enabled || var.hash_key_name != var.ttl_attribute_name
      error_message = "hash_key_name and ttl_attribute_name are both ${var.hash_key_name}. The TTL attribute must be a number attribute different from the partition key."
    }
  }
}

data "aws_iam_policy_document" "access" {
  statement {
    sid = "IdempotencyKeyOperations"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:DescribeTable",
    ]
    resources = [aws_dynamodb_table.keys.arn]
  }

  dynamic "statement" {
    for_each = var.kms_key_arn != null ? [var.kms_key_arn] : []
    content {
      sid       = "UseTableEncryptionKey"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
      resources = [statement.value]
    }
  }
}

resource "aws_iam_policy" "access" {
  count  = var.create_iam_policy ? 1 : 0
  name   = local.effective_iam_policy_name
  path   = var.iam_policy_path
  policy = data.aws_iam_policy_document.access.json
  tags   = local.merged_tags

  lifecycle {
    precondition {
      condition     = length(local.effective_iam_policy_name) <= 128
      error_message = "IAM policy name ${local.effective_iam_policy_name} is longer than the 128 characters IAM allows. Shorten name_prefix or table_name, or set iam_policy_name."
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "throttled_requests" {
  count               = local.effective_enable_alarms ? 1 : 0
  alarm_name          = "${local.effective_table_name}-throttled-requests"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "ThrottledRequests"
  namespace           = "AWS/DynamoDB"
  period              = 60
  statistic           = "Sum"
  threshold           = 0
  alarm_description   = "Triggers when DynamoDB throttles idempotency key operations."
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.alarm_actions
  tags                = local.merged_tags

  dimensions = {
    TableName = aws_dynamodb_table.keys.name
  }

  lifecycle {
    precondition {
      condition     = length(var.alarm_actions) > 0
      error_message = "alarm_actions must not be empty when alarms are enabled (enable_alarms = true or the production profile); an alarm that notifies nobody hides throttling."
    }
  }
}
