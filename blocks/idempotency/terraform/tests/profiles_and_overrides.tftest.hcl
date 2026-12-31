mock_provider "aws" {}

run "dev_profile_applies_safe_defaults" {
  command = plan

  variables {
    table_name    = "idempotency-dev"
    alarm_actions = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    profile       = "dev"
  }

  assert {
    condition     = aws_dynamodb_table.keys.billing_mode == "PAY_PER_REQUEST"
    error_message = "dev profile must default to PAY_PER_REQUEST"
  }

  assert {
    condition     = aws_dynamodb_table.keys.deletion_protection_enabled == false
    error_message = "dev profile must disable deletion protection"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.throttled_requests) == 0
    error_message = "dev profile must not create alarms by default"
  }
}

run "production_profile_and_granular_overrides" {
  command = plan

  variables {
    name_prefix    = "prod-orders"
    table_name     = "idempotency"
    alarm_actions  = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    profile        = "production"
    billing_mode   = "PROVISIONED"
    read_capacity  = 15
    write_capacity = 10
    tags = {
      Team = "platform"
    }
  }

  assert {
    condition     = aws_dynamodb_table.keys.name == "prod-orders-idempotency"
    error_message = "name_prefix must prepend table_name"
  }

  assert {
    condition     = aws_dynamodb_table.keys.billing_mode == "PROVISIONED"
    error_message = "billing_mode override must apply"
  }

  assert {
    condition     = aws_dynamodb_table.keys.deletion_protection_enabled == true
    error_message = "production profile must enable deletion protection"
  }

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.throttled_requests) == 1
    error_message = "production profile must enable throttle alarm"
  }

  assert {
    condition     = aws_dynamodb_table.keys.tags["Team"] == "platform" && aws_dynamodb_table.keys.tags["Profile"] == "production"
    error_message = "tags must merge custom and standard tags"
  }
}

run "identity_tags_win_over_custom_tags" {
  command = plan

  variables {
    table_name = "idempotency"
    tags = {
      Team          = "platform"
      BuildingBlock = "other"
      ManagedBy     = "manual"
      Profile       = "none"
    }
  }

  assert {
    condition     = aws_dynamodb_table.keys.tags["BuildingBlock"] == "idempotency" && aws_dynamodb_table.keys.tags["ManagedBy"] == "terraform"
    error_message = "custom tags must not replace the identity tags of the block"
  }

  assert {
    condition     = aws_dynamodb_table.keys.tags["Profile"] == var.profile && aws_dynamodb_table.keys.tags["Team"] == "platform"
    error_message = "Profile must follow var.profile and custom tags must be kept"
  }
}
