mock_provider "aws" {}

variables {
  table_name = "idempotency-val"
}

run "hash_key_equal_to_ttl_attribute_is_rejected" {
  command = plan

  variables {
    hash_key_name      = "expires_at"
    ttl_attribute_name = "expires_at"
  }

  expect_failures = [aws_dynamodb_table.keys]
}

run "composed_table_name_over_255_chars_is_rejected" {
  command = plan

  variables {
    table_name      = "tttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttt"
    name_prefix     = "pppppppppppppppppppppppppppppppppppppppppppppppppppppppppppp"
    iam_policy_name = "short-access"
  }

  expect_failures = [aws_dynamodb_table.keys]
}

run "default_policy_name_over_128_chars_is_rejected" {
  command = plan

  variables {
    table_name = "ttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttt"
  }

  expect_failures = [aws_iam_policy.access]
}

run "name_prefix_charset_is_enforced" {
  command = plan

  variables {
    name_prefix = "bad prefix!"
  }

  expect_failures = [var.name_prefix]
}

run "hash_key_name_must_not_be_empty" {
  command = plan

  variables {
    hash_key_name = ""
  }

  expect_failures = [var.hash_key_name]
}

run "ttl_attribute_name_must_not_be_empty" {
  command = plan

  variables {
    ttl_attribute_name = ""
  }

  expect_failures = [var.ttl_attribute_name]
}

run "iam_policy_name_charset_is_enforced" {
  command = plan

  variables {
    iam_policy_name = "bad name"
  }

  expect_failures = [var.iam_policy_name]
}

run "long_table_name_is_accepted_with_a_short_policy_name" {
  command = plan

  variables {
    table_name      = "ttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttttt"
    iam_policy_name = "short-access"
  }

  assert {
    condition     = length(aws_dynamodb_table.keys.name) == 255
    error_message = "a 255 character table name is valid"
  }
}
