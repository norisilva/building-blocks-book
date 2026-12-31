mock_provider "aws" {}

variables {
  table_name = "idempotency-keys"
}

run "alarms_without_actions_are_rejected" {
  command = plan

  variables {
    enable_alarms = true
  }

  expect_failures = [aws_cloudwatch_metric_alarm.throttled_requests]
}

run "production_profile_requires_alarm_actions" {
  command = plan

  variables {
    profile = "production"
  }

  expect_failures = [aws_cloudwatch_metric_alarm.throttled_requests]
}

run "alarm_actions_must_be_arns" {
  command = plan

  variables {
    enable_alarms = true
    alarm_actions = ["ops-alerts"]
  }

  expect_failures = [var.alarm_actions]
}

run "alarm_notifies_and_ignores_missing_data" {
  command = plan

  variables {
    enable_alarms = true
    alarm_actions = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.throttled_requests[0].treat_missing_data == "notBreaching"
    error_message = "missing data must not leave the alarm in INSUFFICIENT_DATA"
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.throttled_requests[0].alarm_actions == toset(["arn:aws:sns:us-east-1:123456789012:ops-alerts"])
    error_message = "alarm_actions must reach the alarm"
  }
}
