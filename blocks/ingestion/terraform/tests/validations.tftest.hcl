mock_provider "aws" {}

variables {
  subscription_name = "orders-val"
  input_topics = {
    channel-a = {
      topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-a"
    }
  }
}

run "boundary_values_are_accepted" {
  command = plan

  variables {
    max_receive_count          = 1000
    visibility_timeout_seconds = 43200
    message_retention_seconds  = 60
    dlq_retention_seconds      = 1209600
    receive_wait_time_seconds  = 0
    max_message_size           = 262144
    delay_seconds              = 900
  }

  assert {
    condition     = aws_sqs_queue.subscription["channel-a"].visibility_timeout_seconds == 43200 && aws_sqs_queue.subscription["channel-a"].delay_seconds == 900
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

run "delay_above_900_is_rejected" {
  command = plan

  variables {
    delay_seconds = 901
  }

  expect_failures = [var.delay_seconds]
}

run "max_message_size_above_256_kib_is_rejected" {
  command = plan

  variables {
    max_message_size = 262145
  }

  expect_failures = [var.max_message_size]
}

run "max_message_size_below_1_kib_is_rejected" {
  command = plan

  variables {
    max_message_size = 1023
  }

  expect_failures = [var.max_message_size]
}

run "output_topic_arn_wildcard_is_rejected" {
  command = plan

  variables {
    output_topic_arns = ["*"]
  }

  expect_failures = [var.output_topic_arns]
}

run "input_topic_arn_wildcard_is_rejected" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn = "arn:aws:sns:*:*:*"
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_max_receive_count_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn         = "arn:aws:sns:us-east-1:123456789012:orders-a"
        max_receive_count = 0
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_visibility_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn                  = "arn:aws:sns:us-east-1:123456789012:orders-a"
        visibility_timeout_seconds = 43201
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_retention_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn                 = "arn:aws:sns:us-east-1:123456789012:orders-a"
        message_retention_seconds = 59
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_dlq_retention_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn             = "arn:aws:sns:us-east-1:123456789012:orders-a"
        dlq_retention_seconds = 1209601
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_wait_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn                 = "arn:aws:sns:us-east-1:123456789012:orders-a"
        receive_wait_time_seconds = 21
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_delay_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn     = "arn:aws:sns:us-east-1:123456789012:orders-a"
        delay_seconds = 901
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_filter_policy_scope_is_validated" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn           = "arn:aws:sns:us-east-1:123456789012:orders-a"
        filter_policy       = "{}"
        filter_policy_scope = "Everything"
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "per_topic_dlq_retention_shorter_than_queue_retention_is_rejected" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn                 = "arn:aws:sns:us-east-1:123456789012:orders-a"
        message_retention_seconds = 600
        dlq_retention_seconds     = 300
      }
    }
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

run "fifo_input_topic_is_rejected_because_queues_are_standard" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-a.fifo"
      }
    }
  }

  expect_failures = [var.input_topics]
}

run "queues_are_always_standard" {
  command = plan

  assert {
    condition     = aws_sqs_queue.subscription["channel-a"].name == "orders-val-channel-a" && aws_sqs_queue.dlq["channel-a"].name == "orders-val-channel-a-dlq"
    error_message = "queue names must not carry a FIFO suffix"
  }
}
