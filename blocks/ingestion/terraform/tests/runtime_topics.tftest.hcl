mock_provider "aws" {}

variables {
  subscription_name = "orders-rt"
  input_topics = {
    channel-a = {
      topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-a"
    }
  }
}

run "two_queues_on_the_same_runtime_topic_are_rejected_by_name" {
  command = plan

  variables {
    input_topics = {
      high = {
        topic_arn     = "arn:aws:sns:us-east-1:123456789012:orders-received"
        filter_policy = "{\"tier\":[\"high\"]}"
      }
      low = {
        topic_arn     = "arn:aws:sns:us-east-1:123456789012:orders-received"
        filter_policy = "{\"tier\":[\"low\"]}"
      }
    }
  }

  expect_failures = [output.block_transport_config]
}

run "input_topics_mapped_to_the_same_runtime_name_are_rejected_by_name" {
  command = plan

  variables {
    input_topics = {
      channel-a = {
        topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-a"
      }
      channel-b = {
        topic_arn = "arn:aws:sns:us-east-1:123456789012:orders-b"
      }
    }
    runtime_topic_names = {
      "orders-a" = "orders.received"
      "orders-b" = "orders.received"
    }
  }

  expect_failures = [output.block_transport_config]
}

run "output_topics_with_the_same_runtime_name_are_rejected_by_name" {
  command = plan

  variables {
    output_topic_arns = [
      "arn:aws:sns:us-east-1:123456789012:analyses-decided",
      "arn:aws:sns:eu-west-1:123456789012:analyses-decided",
    ]
  }

  expect_failures = [output.block_transport_config]
}

run "repeated_output_topic_arn_is_accepted" {
  command = plan

  variables {
    output_topic_arns = [
      "arn:aws:sns:us-east-1:123456789012:analyses-decided",
      "arn:aws:sns:us-east-1:123456789012:analyses-decided",
    ]
  }

  assert {
    condition     = output.block_transport_config.topic_arns == { "analyses-decided" = "arn:aws:sns:us-east-1:123456789012:analyses-decided" }
    error_message = "the same ARN listed twice is one runtime topic, not a collision"
  }
}

run "input_and_output_topic_may_share_a_name" {
  command = plan

  variables {
    output_topic_arns = ["arn:aws:sns:eu-west-1:123456789012:orders-a"]
  }

  assert {
    condition     = keys(output.block_transport_config.queue_urls) == ["orders-a"] && keys(output.block_transport_config.topic_arns) == ["orders-a"]
    error_message = "queue_urls and topic_arns are separate maps, so the same name on both sides is not a collision"
  }
}
