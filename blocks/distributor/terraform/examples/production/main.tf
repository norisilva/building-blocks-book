provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "decided" {
  name = "analyses-decided-dist-prod"
}

resource "aws_sns_topic" "accounting" {
  name = "accounting-entries-dist-prod"
}

resource "aws_sns_topic" "analytics" {
  name = "analytics-events-dist-prod"
}

resource "aws_sns_topic" "alerts" {
  name = "distributor-alerts-prod"
}

module "distributor" {
  source                     = "../.."
  name_prefix                = "prod"
  subscription_name          = "orders-distributor"
  alarm_actions              = [aws_sns_topic.alerts.arn]
  profile                    = "production"
  source_topic_arn           = aws_sns_topic.decided.arn
  target_topic_arns          = [aws_sns_topic.accounting.arn, aws_sns_topic.analytics.arn]
  visibility_timeout_seconds = 45
  tags = {
    Domain      = "orders"
    Environment = "production"
  }
}
