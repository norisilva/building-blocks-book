variable "table_name" {
  description = "Base name for the DynamoDB idempotency table."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]{3,255}$", var.table_name))
    error_message = "table_name must be 3 to 255 characters matching [A-Za-z0-9._-]."
  }
}

variable "name_prefix" {
  description = "Optional environment or product prefix prepended to resource names."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]*$", var.name_prefix))
    error_message = "name_prefix must use only the DynamoDB table name characters [A-Za-z0-9._-]."
  }
}

variable "profile" {
  description = "Golden Path operational profile selecting safe defaults dev, standard, or production."
  type        = string
  default     = "standard"

  validation {
    condition     = contains(["dev", "standard", "production"], var.profile)
    error_message = "profile must be one of dev, standard, or production."
  }
}

variable "billing_mode" {
  description = "DynamoDB billing mode override PAY_PER_REQUEST or PROVISIONED."
  type        = string
  default     = null

  validation {
    condition     = var.billing_mode == null || contains(["PAY_PER_REQUEST", "PROVISIONED"], var.billing_mode)
    error_message = "billing_mode must be PAY_PER_REQUEST or PROVISIONED."
  }
}

variable "read_capacity" {
  description = "Provisioned read capacity units when billing_mode is PROVISIONED."
  type        = number
  default     = 5

  validation {
    condition     = var.read_capacity >= 1 && floor(var.read_capacity) == var.read_capacity
    error_message = "read_capacity must be a positive integer."
  }
}

variable "write_capacity" {
  description = "Provisioned write capacity units when billing_mode is PROVISIONED."
  type        = number
  default     = 5

  validation {
    condition     = var.write_capacity >= 1 && floor(var.write_capacity) == var.write_capacity
    error_message = "write_capacity must be a positive integer."
  }
}

variable "table_class" {
  description = "DynamoDB table class STANDARD or STANDARD_INFREQUENT_ACCESS."
  type        = string
  default     = null

  validation {
    condition     = var.table_class == null || contains(["STANDARD", "STANDARD_INFREQUENT_ACCESS"], var.table_class)
    error_message = "table_class must be STANDARD or STANDARD_INFREQUENT_ACCESS."
  }
}

variable "hash_key_name" {
  description = "Partition key attribute name matching idempotency storage.dynamodb_hash_key_name."
  type        = string
  default     = "key"

  validation {
    condition     = length(var.hash_key_name) >= 1 && length(var.hash_key_name) <= 255
    error_message = "hash_key_name must be 1 to 255 characters."
  }
}

variable "ttl_enabled" {
  description = "Enable native DynamoDB TTL expiration for completed and expired leases."
  type        = bool
  default     = true
}

variable "ttl_attribute_name" {
  description = "TTL attribute name matching idempotency storage.dynamodb_ttl_attribute_name."
  type        = string
  default     = "expires_at"

  validation {
    condition     = length(var.ttl_attribute_name) >= 1 && length(var.ttl_attribute_name) <= 255
    error_message = "ttl_attribute_name must be 1 to 255 characters."
  }
}

variable "point_in_time_recovery_enabled" {
  description = "Override point-in-time recovery setting from profile."
  type        = bool
  default     = null
}

variable "deletion_protection_enabled" {
  description = "Override deletion protection setting from profile."
  type        = bool
  default     = null
}

variable "encryption_enabled" {
  description = "Override server-side encryption setting from profile."
  type        = bool
  default     = null
}

variable "kms_key_arn" {
  description = "Optional customer-managed KMS key ARN. Requires server-side encryption to be on (profile or encryption_enabled)."
  type        = string
  default     = null

  validation {
    condition     = var.kms_key_arn == null || can(regex("^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+$", var.kms_key_arn))
    error_message = "kms_key_arn must be a KMS key ARN (arn:aws:kms:<region>:<account>:key/<id>); aliases and bare key ids are not accepted because the IAM policy needs the key ARN."
  }
}

variable "stream_enabled" {
  description = "Override DynamoDB Streams activation."
  type        = bool
  default     = null
}

variable "stream_view_type" {
  description = "DynamoDB stream view type when stream_enabled is true."
  type        = string
  default     = "NEW_AND_OLD_IMAGES"

  validation {
    condition     = contains(["KEYS_ONLY", "NEW_IMAGE", "OLD_IMAGE", "NEW_AND_OLD_IMAGES"], var.stream_view_type)
    error_message = "stream_view_type must be a valid DynamoDB stream view type."
  }
}

variable "create_iam_policy" {
  description = "Whether to create a least-privilege IAM access policy for the block."
  type        = bool
  default     = true
}

variable "iam_policy_name" {
  description = "Optional custom name for the generated IAM policy."
  type        = string
  default     = null

  validation {
    condition     = var.iam_policy_name == null ? true : can(regex("^[A-Za-z0-9+=,.@_-]{1,128}$", var.iam_policy_name))
    error_message = "iam_policy_name must be 1 to 128 characters matching [A-Za-z0-9+=,.@_-]."
  }
}

variable "iam_policy_path" {
  description = "IAM path for the generated policy."
  type        = string
  default     = "/"
}

variable "enable_alarms" {
  description = "Override creation of CloudWatch throttle alarms."
  type        = bool
  default     = null
}

variable "alarm_actions" {
  description = "ARNs notified by the throttle alarm (for example an SNS topic). Required when alarms are enabled, which the production profile does by default."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for arn in var.alarm_actions : can(regex("^arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9]{12}:.+$", arn))])
    error_message = "alarm_actions must contain only ARNs (arn:aws:<service>:<region>:<account>:<resource>)."
  }
}

variable "tags" {
  description = "Custom tags merged onto all created resources. The identity tags ManagedBy, BuildingBlock and Profile always win."
  type        = map(string)
  default     = {}
}
