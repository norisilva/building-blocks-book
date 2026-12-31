locals {
  profile_defaults = {
    dev = {
      billing_mode                = "PAY_PER_REQUEST"
      table_class                 = "STANDARD"
      point_in_time_recovery      = false
      deletion_protection_enabled = false
      encryption_enabled          = false
      stream_enabled              = false
      enable_alarms               = false
    }
    standard = {
      billing_mode                = "PAY_PER_REQUEST"
      table_class                 = "STANDARD"
      point_in_time_recovery      = true
      deletion_protection_enabled = false
      encryption_enabled          = true
      stream_enabled              = false
      enable_alarms               = false
    }
    production = {
      billing_mode                = "PAY_PER_REQUEST"
      table_class                 = "STANDARD"
      point_in_time_recovery      = true
      deletion_protection_enabled = true
      encryption_enabled          = true
      stream_enabled              = false
      enable_alarms               = true
    }
  }

  preset = local.profile_defaults[var.profile]

  effective_table_name          = var.name_prefix != "" ? "${var.name_prefix}-${var.table_name}" : var.table_name
  effective_billing_mode        = coalesce(var.billing_mode, local.preset.billing_mode)
  effective_table_class         = coalesce(var.table_class, local.preset.table_class)
  effective_pitr                = coalesce(var.point_in_time_recovery_enabled, local.preset.point_in_time_recovery)
  effective_deletion_protection = coalesce(var.deletion_protection_enabled, local.preset.deletion_protection_enabled)
  effective_encryption          = coalesce(var.encryption_enabled, local.preset.encryption_enabled)
  effective_stream_enabled      = coalesce(var.stream_enabled, local.preset.stream_enabled)
  effective_enable_alarms       = coalesce(var.enable_alarms, local.preset.enable_alarms)
  effective_iam_policy_name     = coalesce(var.iam_policy_name, "${local.effective_table_name}-access")

  # Identity tags come last: a custom tag cannot replace them.
  merged_tags = merge(
    var.tags,
    {
      ManagedBy     = "terraform"
      BuildingBlock = "idempotency"
      Profile       = var.profile
    }
  )
}
