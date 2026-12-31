mock_provider "aws" {}

variables {
  table_name = "idempotency-enc"
}

run "kms_key_encrypts_table_and_grants_key_usage" {
  command = plan

  variables {
    kms_key_arn = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
  }

  assert {
    condition     = aws_dynamodb_table.keys.server_side_encryption[0].kms_key_arn == var.kms_key_arn
    error_message = "table must be encrypted with the given KMS key"
  }

  assert {
    condition = alltrue([
      for s in data.aws_iam_policy_document.access.statement :
      toset(s.actions) == toset(["kms:Decrypt", "kms:GenerateDataKey*"]) && toset(s.resources) == toset([var.kms_key_arn])
      if s.sid == "UseTableEncryptionKey"
    ]) && contains(data.aws_iam_policy_document.access.statement[*].sid, "UseTableEncryptionKey")
    error_message = "block policy must grant Decrypt and GenerateDataKey on the given key only"
  }
}

run "no_kms_key_means_no_kms_statement" {
  command = plan

  assert {
    condition     = !contains(data.aws_iam_policy_document.access.statement[*].sid, "UseTableEncryptionKey")
    error_message = "block policy must not mention KMS when no key is given"
  }
}

run "explicit_encryption_off_wins_over_profile" {
  command = plan

  variables {
    alarm_actions      = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    profile            = "production"
    encryption_enabled = false
  }

  assert {
    condition     = length(aws_dynamodb_table.keys.server_side_encryption) == 0
    error_message = "explicit encryption_enabled = false must be honoured"
  }
}

run "kms_key_requires_encryption_from_profile" {
  command = plan

  variables {
    alarm_actions = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
    profile       = "dev"
    kms_key_arn   = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
  }

  expect_failures = [aws_dynamodb_table.keys]
}

run "kms_key_requires_encryption_override_on" {
  command = plan

  variables {
    encryption_enabled = false
    kms_key_arn        = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
  }

  expect_failures = [aws_dynamodb_table.keys]
}

run "kms_key_must_be_a_key_arn" {
  command = plan

  variables {
    kms_key_arn = "alias/my-key"
  }

  expect_failures = [var.kms_key_arn]
}
