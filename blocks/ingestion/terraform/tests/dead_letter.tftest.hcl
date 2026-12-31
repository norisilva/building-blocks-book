mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  subscription_name = "orders-ing"
  input_topics = {
    channel-a = {
      topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-a"
    }
  }
}

run "created_dlq_only_accepts_redrive_from_its_subscription_queue" {
  command = apply

  assert {
    condition     = jsondecode(aws_sqs_queue_redrive_allow_policy.dlq["channel-a"].redrive_allow_policy).redrivePermission == "byQueue"
    error_message = "the created DLQ must restrict redrive with byQueue"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue_redrive_allow_policy.dlq["channel-a"].redrive_allow_policy).sourceQueueArns == [aws_sqs_queue.subscription["channel-a"].arn]
    error_message = "only the matching subscription queue may use the created DLQ"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue.subscription["channel-a"].redrive_policy).deadLetterTargetArn == aws_sqs_queue.dlq["channel-a"].arn
    error_message = "the subscription queue must redrive to its created DLQ"
  }
}

run "external_dlq_per_topic_replaces_the_created_one" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-a"
      }
      channel-b = {
        topic_arn              = "arn:aws:sns:us-east-1:123456789012:orders-b"
        create_dlq             = false
        dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
        max_receive_count      = 3
      }
    }
  }

  assert {
    condition     = keys(aws_sqs_queue.dlq) == ["channel-a"] && keys(aws_sqs_queue_redrive_allow_policy.dlq) == ["channel-a"]
    error_message = "a DLQ and its redrive allow policy are created only for topics without an external DLQ"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue.subscription["channel-b"].redrive_policy).deadLetterTargetArn == "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
    error_message = "channel-b must redrive to the external DLQ"
  }

  assert {
    condition     = jsondecode(aws_sqs_queue.subscription["channel-b"].redrive_policy).maxReceiveCount == 3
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
    input_topics = {
      channel-a = {
        topic_arn              = "arn:aws:sns:us-east-1:123456789012:orders-a"
        dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
      }
    }
  }

  expect_failures = [aws_sqs_queue.subscription]
}

run "dead_letter_target_arn_must_be_an_sqs_queue_arn" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn              = "arn:aws:sns:us-east-1:123456789012:orders-a"
        create_dlq             = false
        dead_letter_target_arn = "https://sqs.us-east-1.amazonaws.com/123456789012/shared-dlq"
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "block_policy_allows_permanent_rejection_to_the_dlqs" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn              = "arn:aws:sns:us-east-1:123456789012:orders-a"
        create_dlq             = false
        dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
      }
    }
  }

  assert {
    condition = anytrue([
      for s in data.aws_iam_policy_document.block_access.statement :
      s.sid == "RejectToDeadLetterQueues" && s.actions == toset(["sqs:SendMessage"]) && s.resources == toset(["arn:aws:sqs:us-east-1:123456789012:shared-dlq"])
    ])
    error_message = "the block policy must allow sqs:SendMessage on the DLQs only"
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
    enable_alarms = true
    alarm_actions = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    input_topics = {
      channel-a = {
        topic_arn              = "arn:aws:sns:us-east-1:123456789012:orders-a"
        create_dlq             = false
        dead_letter_target_arn = "arn:aws:sqs:us-east-1:123456789012:shared-dlq"
      }
    }
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.dlq_visible["channel-a"].dimensions["QueueName"] == "shared-dlq"
    error_message = "the alarm must watch the external DLQ"
  }

  assert {
    condition     = aws_cloudwatch_metric_alarm.dlq_visible["channel-a"].treat_missing_data == "notBreaching"
    error_message = "missing data must not leave the alarm in INSUFFICIENT_DATA"
  }
}
