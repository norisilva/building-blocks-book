provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "alerts" {
  name = "idempotency-alerts-prod"
}

module "idempotency" {
  source                         = "../.."
  name_prefix                    = "prod-orders"
  table_name                     = "idempotency-keys"
  profile                        = "production"
  billing_mode                   = "PROVISIONED"
  read_capacity                  = 20
  write_capacity                 = 20
  point_in_time_recovery_enabled = true
  deletion_protection_enabled    = false
  enable_alarms                  = true
  alarm_actions                  = [aws_sns_topic.alerts.arn]
  tags = {
    Domain      = "orders"
    CostCenter  = "platform-core"
    Environment = "production"
  }
}

output "table_arn" {
  value = module.idempotency.table_arn
}

output "iam_policy_arn" {
  value = module.idempotency.iam_policy_arn
}
