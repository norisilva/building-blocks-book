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
  subscription_name = "orders-comm"
  source_topic_arn  = "arn:aws:sns:eu-west-1:123456789012:analyses-decided"
  output_topic_arn  = "arn:aws:sns:eu-west-1:123456789012:communications-dispatches"
}

run "transport_config_is_keyed_by_sns_topic_name_by_default" {
  command = apply

  assert {
    condition = output.block_transport_config == {
      backend    = "aws_sqs_sns"
      aws_region = "eu-west-1"
      queue_urls = { "analyses-decided" = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue" }
      dlq_urls   = { "analyses-decided" = "https://sqs.eu-west-1.amazonaws.com/123456789012/main-queue-dlq" }
      topic_arns = { "communications-dispatches" = "arn:aws:sns:eu-west-1:123456789012:communications-dispatches" }
    }
    error_message = "block_transport_config must mirror the runtime transport section"
  }

  assert {
    condition     = output.dlq_arn == "arn:aws:sqs:eu-west-1:123456789012:main-queue-dlq"
    error_message = "the DLQ ARN must be exported"
  }
}

run "transport_config_uses_runtime_topic_names_when_mapped" {
  command = apply

  variables {
    runtime_topic_names = {
      "analyses-decided"          = "analyses.decided"
      "communications-dispatches" = "communications.dispatches"
    }
  }

  assert {
    condition     = keys(output.block_transport_config.queue_urls) == ["analyses.decided"] && keys(output.block_transport_config.dlq_urls) == ["analyses.decided"]
    error_message = "queue_urls and dlq_urls must be keyed by the runtime source topic"
  }

  assert {
    condition     = keys(output.block_transport_config.topic_arns) == ["communications.dispatches"]
    error_message = "topic_arns must be keyed by the runtime output topic"
  }
}

run "external_dlq_url_is_derived_from_its_arn" {
  command = apply

  variables {
    create_dlq             = false
    dead_letter_target_arn = "arn:aws:sqs:us-east-2:210987654321:shared-dlq"
  }

  assert {
    condition     = output.block_transport_config.dlq_urls["analyses-decided"] == "https://sqs.us-east-2.amazonaws.com/210987654321/shared-dlq"
    error_message = "an external DLQ must still give the runtime a dlq_urls entry"
  }

  assert {
    condition     = output.dlq_arn == "arn:aws:sqs:us-east-2:210987654321:shared-dlq" && output.dlq_url == "https://sqs.us-east-2.amazonaws.com/210987654321/shared-dlq"
    error_message = "dlq_arn and dlq_url must describe the external DLQ"
  }
}
