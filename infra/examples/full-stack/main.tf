terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
}

variable "profile" {
  description = "Operational profile propagated across all composed building blocks."
  type        = string
  default     = "dev"
}

variable "name_prefix" {
  description = "Environment prefix for all composed resources."
  type        = string
  default     = "bb-demo"
}

resource "aws_sns_topic" "channel_a" {
  name = "${var.name_prefix}-orders-channel-a"
}

resource "aws_sns_topic" "decided" {
  name = "${var.name_prefix}-analyses-decided"
}

resource "aws_sns_topic" "accounting" {
  name = "${var.name_prefix}-accounting-entries"
}

resource "aws_sns_topic" "analytics" {
  name = "${var.name_prefix}-analytics-events"
}

resource "aws_sns_topic" "dispatches" {
  name = "${var.name_prefix}-communications-dispatches"
}

resource "aws_sns_topic" "alerts" {
  name = "${var.name_prefix}-alerts"
}

locals {
  # SNS topic names cannot contain dots; the runtime configs use dotted topic names.
  runtime_topic_names = {
    (aws_sns_topic.channel_a.name)  = "orders.channel-a"
    (aws_sns_topic.decided.name)    = "analyses.decided"
    (aws_sns_topic.accounting.name) = "accounting.entries"
    (aws_sns_topic.analytics.name)  = "analytics.events"
    (aws_sns_topic.dispatches.name) = "communications.dispatches"
  }
}

module "idempotency" {
  source        = "../../../blocks/idempotency/terraform"
  name_prefix   = var.name_prefix
  table_name    = "idempotency-keys"
  profile       = var.profile
  alarm_actions = [aws_sns_topic.alerts.arn]
}

module "ingestion" {
  source              = "../../../blocks/ingestion/terraform"
  name_prefix         = var.name_prefix
  subscription_name   = "orders-product"
  runtime_topic_names = local.runtime_topic_names
  profile             = var.profile
  alarm_actions       = [aws_sns_topic.alerts.arn]
  output_topic_arns   = [aws_sns_topic.decided.arn]
  input_topics = {
    channel-a = {
      topic_arn = aws_sns_topic.channel_a.arn
    }
  }
}

module "distributor" {
  source              = "../../../blocks/distributor/terraform"
  name_prefix         = var.name_prefix
  subscription_name   = "orders-distributor"
  runtime_topic_names = local.runtime_topic_names
  profile             = var.profile
  alarm_actions       = [aws_sns_topic.alerts.arn]
  source_topic_arn    = aws_sns_topic.decided.arn
  target_topic_arns   = [aws_sns_topic.accounting.arn, aws_sns_topic.analytics.arn]
}

module "communication" {
  source              = "../../../blocks/communication/terraform"
  name_prefix         = var.name_prefix
  subscription_name   = "orders-communication"
  runtime_topic_names = local.runtime_topic_names
  profile             = var.profile
  alarm_actions       = [aws_sns_topic.alerts.arn]
  source_topic_arn    = aws_sns_topic.decided.arn
  output_topic_arn    = aws_sns_topic.dispatches.arn
}

output "idempotency_table_name" {
  description = "Idempotency DynamoDB table name."
  value       = module.idempotency.table_name
}

output "idempotency_storage_config" {
  description = "storage section for the idempotency block config."
  value       = module.idempotency.block_storage_config
}

output "ingestion_transport_config" {
  description = "transport section for the ingestion block config."
  value       = module.ingestion.block_transport_config
}

output "distributor_transport_config" {
  description = "transport section for the distributor block config."
  value       = module.distributor.block_transport_config
}

output "communication_transport_config" {
  description = "transport section for the communication block config."
  value       = module.communication.block_transport_config
}

output "dlq_arns" {
  description = "Dead-letter queue ARNs per block, for redrive tooling and dashboards."
  value = {
    ingestion     = module.ingestion.dlq_arns
    distributor   = module.distributor.dlq_arn
    communication = module.communication.dlq_arn
  }
}

output "iam_policy_arns" {
  description = "Least-privilege policy ARN of each block, to attach to its workload role."
  value = {
    idempotency   = module.idempotency.iam_policy_arn
    ingestion     = module.ingestion.iam_policy_arn
    distributor   = module.distributor.iam_policy_arn
    communication = module.communication.iam_policy_arn
  }
}

output "alerts_topic_name" {
  description = "SNS topic that receives the alarms of every block."
  value       = aws_sns_topic.alerts.name
}

output "ingestion_queue_urls" {
  description = "Ingestion subscription queue URLs keyed by input topic short name."
  value       = module.ingestion.queue_urls
}

output "distributor_queue_url" {
  description = "Distributor subscription queue URL."
  value       = module.distributor.queue_url
}

output "communication_queue_url" {
  description = "Communication subscription queue URL."
  value       = module.communication.queue_url
}
