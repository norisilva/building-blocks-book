mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }

  override_resource {
    target = aws_sqs_queue.subscription
    values = {
      arn = "arn:aws:sqs:eu-west-1:123456789012:main-queue"
      url = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue"
    }
  }

  override_resource {
    target = aws_sqs_queue.dlq
    values = {
      arn = "arn:aws:sqs:eu-west-1:123456789012:main-queue-dlq"
      url = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue-dlq"
    }
  }
}

variables {
  subscription_name = "orders"
  output_topic_arns = ["arn:aws:sns:eu-west-1:123456789012:analyses-decided"]
  input_topics = {
    channel-a = {
      topic_arn = "arn:aws:sns:eu-west-1:123456789012:orders-channel-a"
    }
    channel-b = {
      topic_arn              = "arn:aws:sns:eu-west-1:123456789012:orders-channel-b"
      create_dlq             = false
      dead_letter_target_arn = "arn:aws:sqs:us-east-2:210987654321:shared-dlq"
    }
  }
}

run "transport_config_is_keyed_by_sns_topic_name_by_default" {
  command = apply

  assert {
    condition = output.block_transport_config == {
      backend    = "aws_sqs_sns"
      aws_region = "eu-west-1"
      queue_urls = {
        "orders-channel-a" = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue"
        "orders-channel-b" = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue"
      }
      dlq_urls = {
        "orders-channel-a" = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue-dlq"
        "orders-channel-b" = "https://sqs.us-east-2.amazonaws.com/210987654321/shared-dlq"
      }
      topic_arns = { "analyses-decided" = "arn:aws:sns:eu-west-1:123456789012:analyses-decided" }
    }
    error_message = "block_transport_config must mirror the runtime transport section"
  }

  assert {
    condition = output.dlq_arns == {
      channel-a = "arn:aws:sqs:eu-west-1:123456789012:main-queue-dlq"
      channel-b = "arn:aws:sqs:us-east-2:210987654321:shared-dlq"
    }
    error_message = "dlq_arns must cover created and external DLQs, keyed like input_topics"
  }

  assert {
    condition     = output.dlq_urls["channel-b"] == "https://sqs.us-east-2.amazonaws.com/210987654321/shared-dlq"
    error_message = "dlq_urls must include the external DLQ"
  }
}

run "transport_config_uses_runtime_topic_names_when_mapped" {
  command = apply

  variables {
    runtime_topic_names = {
      "orders-channel-a" = "orders.channel-a"
      "analyses-decided" = "analyses.decided"
    }
  }

  assert {
    condition     = keys(output.block_transport_config.queue_urls) == ["orders-channel-b", "orders.channel-a"] && keys(output.block_transport_config.dlq_urls) == ["orders-channel-b", "orders.channel-a"]
    error_message = "queue_urls and dlq_urls must be keyed by the runtime input topics, falling back to the SNS name"
  }

  assert {
    condition     = keys(output.block_transport_config.topic_arns) == ["analyses.decided"]
    error_message = "topic_arns must be keyed by the runtime output topic"
  }
}
