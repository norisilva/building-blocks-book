mock_provider "aws" {}

variables {
  subscription_name = "orders-rt"
  source_topic_arn  = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
  target_topic_arns = ["arn:aws:sns:us-east-1:123456789012:accounting"]
}

run "target_topics_with_the_same_runtime_name_are_rejected_by_name" {
  command = plan

  variables {
    target_topic_arns = [
      "arn:aws:sns:us-east-1:123456789012:accounting",
      "arn:aws:sns:eu-west-1:123456789012:accounting",
    ]
  }

  expect_failures = [output.block_transport_config]
}

run "target_topics_mapped_to_the_same_runtime_name_are_rejected_by_name" {
  command = plan

  variables {
    target_topic_arns = [
      "arn:aws:sns:us-east-1:123456789012:accounting",
      "arn:aws:sns:us-east-1:123456789012:analytics",
    ]
    runtime_topic_names = {
      "accounting" = "projections"
      "analytics"  = "projections"
    }
  }

  expect_failures = [output.block_transport_config]
}

run "repeated_target_topic_arn_is_accepted" {
  command = plan

  variables {
    target_topic_arns = [
      "arn:aws:sns:us-east-1:123456789012:accounting",
      "arn:aws:sns:us-east-1:123456789012:accounting",
    ]
  }

  assert {
    condition     = output.block_transport_config.topic_arns == { "accounting" = "arn:aws:sns:us-east-1:123456789012:accounting" }
    error_message = "the same ARN listed twice is one runtime topic, not a collision"
  }
}

run "source_and_target_topic_may_share_a_name" {
  command = plan

  variables {
    target_topic_arns = ["arn:aws:sns:eu-west-1:123456789012:analyses-decided"]
  }

  assert {
    condition     = keys(output.block_transport_config.queue_urls) == ["analyses-decided"] && keys(output.block_transport_config.topic_arns) == ["analyses-decided"]
    error_message = "queue_urls and topic_arns are separate maps, so the same name on both sides is not a collision"
  }
}
