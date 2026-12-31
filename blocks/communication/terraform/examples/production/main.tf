provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "decided" {
  name = "analyses-decided-comm-prod"
}

resource "aws_sns_topic" "dispatches" {
  name = "communications-dispatches-prod"
}

resource "aws_sns_topic" "alerts" {
  name = "communication-alerts-prod"
}

module "communication" {
  source                     = "../.."
  name_prefix                = "prod"
  subscription_name          = "orders-communication"
  alarm_actions              = [aws_sns_topic.alerts.arn]
  profile                    = "production"
  source_topic_arn           = aws_sns_topic.decided.arn
  output_topic_arn           = aws_sns_topic.dispatches.arn
  visibility_timeout_seconds = 45
  tags = {
    Domain      = "orders"
    Environment = "production"
  }
}
