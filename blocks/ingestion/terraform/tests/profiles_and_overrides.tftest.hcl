mock_provider "aws" {}

run "per_topic_overrides_and_production_defaults" {
  command = plan

  variables {
    alarm_actions     = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    name_prefix       = "prod"
    subscription_name = "orders-ing"
    profile           = "production"
    output_topic_arns = ["arn:aws:sns:us-east-1:123456789012:analyses-decided"]
    input_topics = {
      channel-a = {
        topic_arn                  = "arn:aws:sns:us-east-1:123456789012:orders-a"
        visibility_timeout_seconds = 45
        max_receive_count          = 7
      }
      channel-b = {
        topic_arn              = "arn:aws:sns:us-east-1:123456789012:orders-b"
        create_dlq             = false
        dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
      }
    }
    tags = {
      Domain = "orders"
    }
  }

  assert {
    condition     = aws_sqs_queue.subscription["channel-a"].visibility_timeout_seconds == 45
    error_message = "channel-a visibility override must apply"
  }

  assert {
    condition     = aws_sqs_queue.subscription["channel-b"].visibility_timeout_seconds == 60
    error_message = "channel-b must inherit production profile visibility timeout"
  }

  assert {
    condition     = contains(keys(aws_sqs_queue.dlq), "channel-a") && !contains(keys(aws_sqs_queue.dlq), "channel-b")
    error_message = "create_dlq per-topic override must control DLQ creation"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.dlq_visible) == 2
    error_message = "production profile must create a DLQ alarm per input topic, created or external DLQ"
  }
}
