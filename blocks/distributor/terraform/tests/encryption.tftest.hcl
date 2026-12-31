mock_provider "aws" {}

variables {
  alarm_actions     = ["arn:aws:sns:us-east-1:123456789012:ops-alerts"]
  subscription_name = "orders-enc"
  source_topic_arn  = "arn:aws:sns:us-east-1:123456789012:analyses-decided"
  target_topic_arns = ["arn:aws:sns:us-east-1:123456789012:accounting"]
}

run "kms_key_disables_managed_sse_and_grants_key_usage" {
  command = plan

  variables {
    profile           = "production"
    kms_master_key_id = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
  }

  assert {
    condition     = local.effective_sse == null
    error_message = "sqs_managed_sse_enabled must be left unset when a KMS key is given"
  }

  assert {
    condition     = aws_sqs_queue.subscription.kms_master_key_id == var.kms_master_key_id && aws_sqs_queue.dlq[0].kms_master_key_id == var.kms_master_key_id
    error_message = "queue and DLQ must use the same KMS key"
  }

  assert {
    condition     = contains(data.aws_iam_policy_document.block_access.statement[*].sid, "UseQueueEncryptionKey")
    error_message = "block policy must grant usage of the queue KMS key"
  }

  assert {
    condition = alltrue([
      for s in data.aws_iam_policy_document.block_access.statement :
      toset(s.actions) == toset(["kms:Decrypt", "kms:GenerateDataKey*"]) && toset(s.resources) == toset([var.kms_master_key_id])
      if s.sid == "UseQueueEncryptionKey"
    ])
    error_message = "KMS statement must be limited to Decrypt and GenerateDataKey on the given key"
  }
}

run "no_kms_key_means_no_kms_statement" {
  command = plan

  assert {
    condition     = local.effective_sse == true
    error_message = "standard profile must enable SQS managed SSE"
  }

  assert {
    condition     = !contains(data.aws_iam_policy_document.block_access.statement[*].sid, "UseQueueEncryptionKey")
    error_message = "block policy must not mention KMS when no key is given"
  }
}

run "dev_profile_leaves_sse_at_provider_default" {
  command = plan

  variables {
    profile = "dev"
  }

  assert {
    condition     = local.effective_sse == null
    error_message = "dev profile must not force SSE off"
  }
}

run "explicit_false_override_wins_over_profile" {
  command = plan

  variables {
    profile                 = "production"
    sqs_managed_sse_enabled = false
  }

  assert {
    condition     = local.effective_sse == false
    error_message = "explicit sqs_managed_sse_enabled = false must be honoured"
  }
}

run "kms_key_must_be_a_key_arn" {
  command = plan

  variables {
    kms_master_key_id = "alias/my-key"
  }

  expect_failures = [var.kms_master_key_id]
}
