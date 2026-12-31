provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "channel_a" {
  name = "orders-channel-a-prod"
}

resource "aws_sns_topic" "channel_b" {
  name = "orders-channel-b-prod"
}

resource "aws_sns_topic" "decided" {
  name = "analyses-decided-prod"
}

resource "aws_sns_topic" "alerts" {
  name = "ingestion-alerts-prod"
}

module "ingestion" {
  source            = "../.."
  name_prefix       = "prod"
  subscription_name = "orders-analysis"
  alarm_actions     = [aws_sns_topic.alerts.arn]
  profile           = "production"
  output_topic_arns = [aws_sns_topic.decided.arn]
  input_topics = {
    channel-a = {
      topic_arn                  = aws_sns_topic.channel_a.arn
      visibility_timeout_seconds = 45
      max_receive_count          = 6
    }
    channel-b = {
      topic_arn                  = aws_sns_topic.channel_b.arn
      visibility_timeout_seconds = 90
      receive_wait_time_seconds  = 20
    }
  }
  tags = {
    Domain      = "orders"
    Environment = "production"
  }
}

output "queue_urls" {
  value = module.ingestion.queue_urls
}
