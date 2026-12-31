mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }

  override_resource {
    target = aws_dynamodb_table.keys
    values = {
      arn = "arn:aws:dynamodb:eu-west-1:123456789012:table/idempotency-keys"
    }
  }
}

variables {
  table_name = "idempotency-keys"
}

run "storage_config_carries_the_table_region" {
  command = apply

  assert {
    condition = output.block_storage_config == {
      backend                     = "dynamodb"
      dynamodb_table_name         = "idempotency-keys"
      dynamodb_region             = "eu-west-1"
      dynamodb_hash_key_name      = "key"
      dynamodb_ttl_attribute_name = "expires_at"
    }
    error_message = "block_storage_config must mirror the runtime storage section, region included"
  }
}
