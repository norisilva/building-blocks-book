mock_provider "aws" {}

run "distributor_dev_and_production_profiles" {
  command = plan

  variables {
    alarm_actions              = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    name_prefix                = "prod"
    subscription_name          = "orders-dist"
    profile                    = "production"
    source_topic_arn           = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
    target_topic_arns          = ["arn:aws:sns:us-east-1:123456789012:accounting", "arn:aws:sns:us-east-1:123456789012:analytics"]
    visibility_timeout_seconds = 90
  }

  assert {
    condition     = aws_sqs_queue.subscription.name == "prod-orders-dist"
    error_message = "name_prefix must apply to subscription queue"
  }

  assert {
    condition     = aws_sqs_queue.subscription.visibility_timeout_seconds == 90
    error_message = "visibility_timeout_seconds override must apply"
  }

  assert {
    condition     = aws_sqs_queue.subscription.sqs_managed_sse_enabled == true
    error_message = "production profile must enable SSE"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.dlq_visible) == 1
    error_message = "production profile must enable DLQ alarm"
  }
}
