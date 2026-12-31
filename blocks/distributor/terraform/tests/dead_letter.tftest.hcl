mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  subscription_name = "orders-dist"
  source_topic_arn  = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
  target_topic_arns = ["arn:aws:sns:us-east-1:123456789012:accounting"]
}

run "created_dlq_only_accepts_redrive_from_the_subscription_queue" {
  command = apply

  assert {
    condition     = jsondecode(aws_sqs_queue_redrive_allow_policy.dlq[0].redrive_allow_policy).redrivePermission == "byQueue"
    error_message = "the created DLQ must restrict redrive with byQueue"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue_redrive_allow_policy.dlq[0].redrive_allow_policy).sourceQueueArns == [aws_sqs_queue.subscription.arn]
    error_message = "only the subscription queue may use the created DLQ"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue.subscription.redrive_policy).deadLetterTargetArn == aws_sqs_queue.dlq[0].arn
    error_message = "the subscription queue must redrive to the created DLQ"
  }
}

run "external_dlq_replaces_the_created_one" {
  command = plan

  variables {
    create_dlq             = false
    dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
  }

  assert {
    condition     = length(aws_sqs_queue.dlq) == 0 && length(aws_sqs_queue_redrive_allow_policy.dlq) == 0
    error_message = "no DLQ and no redrive allow policy may be created for an external DLQ"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue.subscription.redrive_policy).deadLetterTargetArn == "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
    error_message = "the subscription queue must redrive to the external DLQ"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue.subscription.redrive_policy).maxReceiveCount == 5
    error_message = "max_receive_count must apply to the external DLQ"
  }
}

run "queue_without_a_dead_letter_path_is_rejected" {
  command = plan

  variables {
    create_dlq = false
  }

  expect_failures = [aws_sqs_queue.subscription]
}

run "external_dlq_together_with_a_created_dlq_is_rejected" {
  command = plan

  variables {
    dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
  }

  expect_failures = [aws_sqs_queue.subscription]
}

run "dead_letter_target_arn_must_be_an_sqs_queue_arn" {
  command = plan

  variables {
    create_dlq             = false
    dead_letter_target_arn = "https://sqs.us-east-1.amazonaws.com/123456789012/shared-dlq"
  }

  expect_failures = [var.dead_letter_target_arn]
}

run "block_policy_allows_permanent_rejection_to_the_dlq" {
  command = plan

  variables {
    create_dlq             = false
    dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
  }

  assert {
    condition = anytrue([
      for s in data.aws_iam_policy_document.block_access.statement :
      s.sid == "RejectToDeadLetterQueue" && s.actions == toset(["sqs:SendMessage"]) && s.resources == toset(["arn:aws:sqs:us-east-1:123456789012:shared-dlq"])
    ])
    error_message = "the block policy must allow sqs:SendMessage on the DLQ only"
  }
}

run "alarms_without_actions_are_rejected" {
  command = plan

  variables {
    enable_alarms = true
  }

  expect_failures = [aws_cloudwatch_metric_alarm.dlq_visible]
}

run "production_profile_requires_alarm_actions" {
  command = plan

  variables {
    profile = "production"
  }

  expect_failures = [aws_cloudwatch_metric_alarm.dlq_visible]
}

run "alarm_actions_must_be_arns" {
  command = plan

  variables {
    enable_alarms = true
    alarm_actions = ["ops-alerts"]
  }

  expect_failures = [var.alarm_actions]
}

run "alarm_watches_the_external_dlq_and_ignores_missing_data" {
  command = plan

  variables {
    enable_alarms          = true
    alarm_actions          = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    create_dlq             = false
    dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.dlq_visible[0].dimensions["QueueName"] == "shared-dlq"
    error_message = "the alarm must watch the external DLQ"
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.dlq_visible[0].treat_missing_data == "notBreaching"
    error_message = "missing data must not leave the alarm in INSUFFICIENT_DATA"
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.dlq_visible[0].alarm_actions == toset(["arn:aws:sns:us-east-1:123456789012:ops-alerts"])
    error_message = "alarm_actions must reach the alarm"
  }
}
