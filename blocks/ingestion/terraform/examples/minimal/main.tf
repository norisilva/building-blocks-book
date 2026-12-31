provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "channel_a" {
  name = "orders-channel-a-minimal"
}

module "ingestion" {
  source            = "../.."
  subscription_name = "product-minimal"
  profile           = "dev"
  input_topics = {
    channel-a = {
      topic_arn = aws_sns_topic.channel_a.arn
    }
  }
}

output "queue_urls" {
  value = module.ingestion.queue_urls
}
