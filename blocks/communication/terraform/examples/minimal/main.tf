provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "decided" {
  name = "analyses-decided-comm-min"
}

resource "aws_sns_topic" "dispatches" {
  name = "communications-dispatches-min"
}

module "communication" {
  source            = "../.."
  subscription_name = "communication-minimal"
  profile           = "dev"
  source_topic_arn  = aws_sns_topic.decided.arn
  output_topic_arn  = aws_sns_topic.dispatches.arn
}
