mock_provider "aws" {}

variables {
  subscription_name = "orders-val"
  source_topic_arn  = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
  target_topic_arns = ["arn:aws:sns:us-east-1:123456789012:accounting"]
}

run "boundary_values_are_accepted" {
  command = plan

  variables {
    max_receive_count          = 1000
    visibility_timeout_seconds = 43200
    message_retention_seconds  = 60
    dlq_retention_seconds      = 1209600
    receive_wait_time_seconds  = 0
  }

  assert {
    condition     = aws_sqs_queue.subscription.visibility_timeout_seconds == 43200 && aws_sqs_queue.subscription.receive_wait_time_seconds == 0
    error_message = "boundary values must be accepted as given"
  }
}

run "max_receive_count_below_one_is_rejected" {
  command = plan

  variables {
    max_receive_count = 0
  }

  expect_failures = [var.max_receive_count]
}

run "max_receive_count_above_1000_is_rejected" {
  command = plan

  variables {
    max_receive_count = 1001
  }

  expect_failures = [var.max_receive_count]
}

run "max_receive_count_must_be_an_integer" {
  command = plan

  variables {
    max_receive_count = 2.5
  }

  expect_failures = [var.max_receive_count]
}

run "visibility_timeout_above_12_hours_is_rejected" {
  command = plan

  variables {
    visibility_timeout_seconds = 43201
  }

  expect_failures = [var.visibility_timeout_seconds]
}

run "visibility_timeout_negative_is_rejected" {
  command = plan

  variables {
    visibility_timeout_seconds = -1
  }

  expect_failures = [var.visibility_timeout_seconds]
}

run "message_retention_below_60_is_rejected" {
  command = plan

  variables {
    message_retention_seconds = 59
  }

  expect_failures = [var.message_retention_seconds]
}

run "dlq_retention_above_14_days_is_rejected" {
  command = plan

  variables {
    dlq_retention_seconds = 1209601
  }

  expect_failures = [var.dlq_retention_seconds]
}

run "receive_wait_above_20_is_rejected" {
  command = plan

  variables {
    receive_wait_time_seconds = 21
  }

  expect_failures = [var.receive_wait_time_seconds]
}

run "name_prefix_charset_is_enforced" {
  command = plan

  variables {
    name_prefix = "Bad_Prefix!"
  }

  expect_failures = [var.name_prefix]
}

run "source_topic_arn_wildcard_is_rejected" {
  command = plan

  variables {
    source_topic_arn = "*"
  }

  expect_failures = [var.source_topic_arn]
}

run "target_topic_arn_wildcard_is_rejected" {
  command = plan

  variables {
    target_topic_arns = ["arn:aws:sns:us-east-1:123456789012:*"]
  }

  expect_failures = [var.target_topic_arns]
}

run "target_topic_arns_must_not_be_empty" {
  command = plan

  variables {
    target_topic_arns = []
  }

  expect_failures = [var.target_topic_arns]
}

run "dlq_retention_shorter_than_queue_retention_is_rejected" {
  command = plan

  variables {
    message_retention_seconds = 600
    dlq_retention_seconds     = 300
  }

  expect_failures = [aws_sqs_queue.subscription]
}

run "composed_queue_name_over_80_chars_is_rejected" {
  command = plan

  variables {
    name_prefix = "pppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppp"
  }

  expect_failures = [aws_sqs_queue.subscription]
}
