mock_provider "aws" {}

variables {
  subscription_name = "orders"
  alarm_actions     = ["arn:aws:sns:us-east-1:123456789012:alerts"]
  input_topics = {
    channel-a = {
      topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-channel-a"
    }
  }
}

run "dev_profile_defaults" {
  command = plan

  variables {
    profile = "dev"
  }

  assert {
    condition     = aws_sqs_queue.subscription["channel-a"].message_retention_seconds == 86400 && aws_sqs_queue.subscription["channel-a"].receive_wait_time_seconds == 5
    error_message = "dev profile must set retention 86400 and long polling 5"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.dlq_visible) == 0
    error_message = "dev profile must create 0 DLQ alarm(s)"
  }
}

run "standard_profile_defaults" {
  command = plan

  variables {
    profile = "standard"
  }

  assert {
    condition     = aws_sqs_queue.subscription["channel-a"].message_retention_seconds == 345600 && aws_sqs_queue.subscription["channel-a"].receive_wait_time_seconds == 10
    error_message = "standard profile must set retention 345600 and long polling 10"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.dlq_visible) == 0
    error_message = "standard profile must create 0 DLQ alarm(s)"
  }
}

run "production_profile_defaults" {
  command = plan

  variables {
    profile = "production"
  }

  assert {
    condition     = aws_sqs_queue.subscription["channel-a"].message_retention_seconds == 604800 && aws_sqs_queue.subscription["channel-a"].receive_wait_time_seconds == 20
    error_message = "production profile must set retention 604800 and long polling 20"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.dlq_visible) == 1
    error_message = "production profile must create 1 DLQ alarm(s)"
  }
}
