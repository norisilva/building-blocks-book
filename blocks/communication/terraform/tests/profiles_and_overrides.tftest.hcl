mock_provider "aws" {}

run "communication_production_profile" {
  command = plan

  variables {
    alarm_actions     = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    name_prefix       = "prod"
    subscription_name = "orders-comm"
    profile           = "production"
    source_topic_arn  = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
    output_topic_arn  = "arn:aws:sns:us-east-1:123456789012:dispatches"
    create_iam_policy = false
  }

  assert {
    condition     = aws_sqs_queue.subscription.receive_wait_time_seconds == 20
    error_message = "production profile must configure 20s long polling"
  }

  assert {
    condition     = length(aws_iam_policy.block_access) == 0
    error_message = "create_iam_policy=false must skip IAM policy creation"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.dlq_visible) == 1
    error_message = "production profile must create DLQ alarm"
  }
}
