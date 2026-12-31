mock_provider "aws" {}

variables {
  subscription_name = "orders-rt"
  source_topic_arn  = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
  output_topic_arn  = "arn:aws:sns:us-east-1:123456789012:communications-dispatches"
}

run "source_and_output_topic_may_share_a_name" {
  command = plan

  variables {
    output_topic_arn = "arn:aws:sns:eu-west-1:123456789012:analyses-decided"
  }

  assert {
    condition     = keys(output.block_transport_config.queue_urls) == ["analyses-decided"] && keys(output.block_transport_config.topic_arns) == ["analyses-decided"]
    error_message = "queue_urls and topic_arns are separate maps, so the same name on both sides is not a collision"
  }
}

run "source_and_output_topic_may_map_to_the_same_runtime_name" {
  command = plan

  variables {
    runtime_topic_names = {
      "analyses-decided"          = "events"
      "communications-dispatches" = "events"
    }
  }

  assert {
    condition     = keys(output.block_transport_config.queue_urls) == ["events"] && keys(output.block_transport_config.topic_arns) == ["events"]
    error_message = "one source and one output topic can never collide inside queue_urls or topic_arns"
  }
}
