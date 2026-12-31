mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }

  override_resource {
    target = aws_sns_topic.channel_a
    values = {
      arn = "arn:aws:sns:us-east-1:123456789012:bb-demo-orders-channel-a"
    }
  }

  override_resource {
    target = aws_sns_topic.decided
    values = {
      arn = "arn:aws:sns:us-east-1:123456789012:bb-demo-analyses-decided"
    }
  }

  override_resource {
    target = aws_sns_topic.accounting
    values = {
      arn = "arn:aws:sns:us-east-1:123456789012:bb-demo-accounting-entries"
    }
  }

  override_resource {
    target = aws_sns_topic.analytics
    values = {
      arn = "arn:aws:sns:us-east-1:123456789012:bb-demo-analytics-events"
    }
  }

  override_resource {
    target = aws_sns_topic.dispatches
    values = {
      arn = "arn:aws:sns:us-east-1:123456789012:bb-demo-communications-dispatches"
    }
  }

  override_resource {
    target = aws_sns_topic.alerts
    values = {
      arn = "arn:aws:sns:us-east-1:123456789012:bb-demo-alerts"
    }
  }

}

run "every_block_exports_a_runtime_config_keyed_by_runtime_topic" {
  command = apply

  assert {
    condition     = keys(output.ingestion_transport_config.queue_urls) == ["orders.channel-a"] && keys(output.ingestion_transport_config.dlq_urls) == ["orders.channel-a"] && keys(output.ingestion_transport_config.topic_arns) == ["analyses.decided"]
    error_message = "ingestion transport config must use the runtime topic names"
  }

  assert {
    condition     = keys(output.distributor_transport_config.queue_urls) == ["analyses.decided"] && keys(output.distributor_transport_config.topic_arns) == ["accounting.entries", "analytics.events"]
    error_message = "distributor transport config must use the runtime topic names"
  }

  assert {
    condition     = keys(output.communication_transport_config.queue_urls) == ["analyses.decided"] && keys(output.communication_transport_config.topic_arns) == ["communications.dispatches"]
    error_message = "communication transport config must use the runtime topic names"
  }

  assert {
    condition     = output.idempotency_storage_config.dynamodb_table_name == "bb-demo-idempotency-keys"
    error_message = "idempotency storage config must name the composed table"
  }

  assert {
    condition     = length(output.iam_policy_arns) == 4
    error_message = "the policy ARN of each of the four blocks must be exported"
  }
}

run "production_profile_composes_with_alarms_routed_to_the_alerts_topic" {
  command = plan

  variables {
    profile = "production"
  }

  assert {
    condition     = output.alerts_topic_name == "bb-demo-alerts"
    error_message = "the production profile must plan with the alerts topic as alarm action"
  }
}
