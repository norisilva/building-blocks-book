provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "decided" {
  name = "analyses-decided-dist-min"
}

resource "aws_sns_topic" "analytics" {
  name = "analytics-events-dist-min"
}

module "distributor" {
  source            = "../.."
  subscription_name = "distributor-minimal"
  profile           = "dev"
  source_topic_arn  = aws_sns_topic.decided.arn
  target_topic_arns = [aws_sns_topic.analytics.arn]
}
