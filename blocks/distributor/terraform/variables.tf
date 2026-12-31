variable "subscription_name" {
  description = "Subscription name matching distributor configuration."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{0,40}$", var.subscription_name))
    error_message = "subscription_name must be lowercase alphanumeric and hyphens."
  }
}

variable "name_prefix" {
  description = "Optional environment prefix."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^([a-z0-9][a-z0-9-]*)?$", var.name_prefix))
    error_message = "name_prefix must be empty or lowercase alphanumeric and hyphens, starting with a letter or digit."
  }
}

variable "profile" {
  description = "Golden Path operational profile dev, standard, or production."
  type        = string
  default     = "standard"

  validation {
    condition     = contains(["dev", "standard", "production"], var.profile)
    error_message = "profile must be dev, standard, or production."
  }
}

variable "source_topic_arn" {
  description = "Existing source SNS topic ARN consumed by distributor."
  type        = string

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:sns:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,256}$", var.source_topic_arn))
    error_message = "source_topic_arn must be a full SNS topic ARN (arn:aws:sns:<region>:<account>:<topic>); wildcards and FIFO topics are not accepted."
  }
}

variable "target_topic_arns" {
  description = "List of downstream SNS topic ARNs distributor is permitted to publish projections to."
  type        = list(string)

  validation {
    condition     = length(var.target_topic_arns) > 0
    error_message = "Provide at least one target_topic_arn."
  }

  validation {
    condition     = alltrue([for arn in var.target_topic_arns : can(regex("^arn:aws[a-z-]*:sns:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,256}$", arn))])
    error_message = "target_topic_arns must contain only full SNS topic ARNs (arn:aws:sns:<region>:<account>:<topic>); wildcards and FIFO topics are not accepted."
  }
}

variable "filter_policy" {
  description = "Optional JSON SNS subscription filter policy."
  type        = string
  default     = null
}

variable "visibility_timeout_seconds" {
  description = "Override SQS visibility timeout in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.visibility_timeout_seconds == null ? true : (var.visibility_timeout_seconds >= 0 && var.visibility_timeout_seconds <= 43200 && floor(var.visibility_timeout_seconds) == var.visibility_timeout_seconds)
    error_message = "visibility_timeout_seconds must be an integer from 0 to 43200 (SQS visibility timeout limit)."
  }
}

variable "max_receive_count" {
  description = "Override max deliveries before routing to DLQ."
  type        = number
  default     = null

  validation {
    condition     = var.max_receive_count == null ? true : (var.max_receive_count >= 1 && var.max_receive_count <= 1000 && floor(var.max_receive_count) == var.max_receive_count)
    error_message = "max_receive_count must be an integer from 1 to 1000 (SQS redrive limit)."
  }
}

variable "message_retention_seconds" {
  description = "Override main queue retention in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.message_retention_seconds == null ? true : (var.message_retention_seconds >= 60 && var.message_retention_seconds <= 1209600 && floor(var.message_retention_seconds) == var.message_retention_seconds)
    error_message = "message_retention_seconds must be an integer from 60 to 1209600 (SQS retention limit)."
  }
}

variable "dlq_retention_seconds" {
  description = "Override DLQ retention in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.dlq_retention_seconds == null ? true : (var.dlq_retention_seconds >= 60 && var.dlq_retention_seconds <= 1209600 && floor(var.dlq_retention_seconds) == var.dlq_retention_seconds)
    error_message = "dlq_retention_seconds must be an integer from 60 to 1209600 (SQS retention limit)."
  }
}

variable "receive_wait_time_seconds" {
  description = "Override SQS long polling wait time in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.receive_wait_time_seconds == null ? true : (var.receive_wait_time_seconds >= 0 && var.receive_wait_time_seconds <= 20 && floor(var.receive_wait_time_seconds) == var.receive_wait_time_seconds)
    error_message = "receive_wait_time_seconds must be an integer from 0 to 20 (SQS long polling limit)."
  }
}

variable "kms_master_key_id" {
  description = "Optional customer-managed KMS key ARN for queue and DLQ encryption. When set, SQS managed SSE is left unset. The key policy must also allow sns.amazonaws.com to use the key for topic deliveries."
  type        = string
  default     = null

  validation {
    condition     = var.kms_master_key_id == null || can(regex("^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+$", var.kms_master_key_id))
    error_message = "kms_master_key_id must be a KMS key ARN (arn:aws:kms:<region>:<account>:key/<id>); aliases and bare key ids are not accepted because the IAM policy needs the key ARN."
  }
}

variable "sqs_managed_sse_enabled" {
  description = "Override SQS managed SSE. Ignored when kms_master_key_id is set. Null keeps the profile default (dev leaves the provider default)."
  type        = bool
  default     = null
}

variable "create_dlq" {
  description = "Create a dead-letter queue for the distributor subscription. When false, dead_letter_target_arn is required: the queue always has a dead-letter path."
  type        = bool
  default     = true
}

variable "dead_letter_target_arn" {
  description = "ARN of an existing SQS dead-letter queue, used only with create_dlq = false. Its redrive allow policy, retention and encryption are managed by its owner."
  type        = string
  default     = null

  validation {
    condition     = var.dead_letter_target_arn == null ? true : can(regex("^arn:aws[a-z-]*:sqs:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,80}$", var.dead_letter_target_arn))
    error_message = "dead_letter_target_arn must be a standard SQS queue ARN (arn:aws:sqs:<region>:<account>:<queue>)."
  }
}

variable "create_iam_policy" {
  description = "Create least-privilege IAM policy covering source consumption and target publication."
  type        = bool
  default     = true
}

variable "enable_alarms" {
  description = "Override creation of CloudWatch DLQ alarms."
  type        = bool
  default     = null
}

variable "alarm_actions" {
  description = "ARNs notified by the DLQ alarm (for example an SNS topic). Required when alarms are enabled, which the production profile does by default."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for arn in var.alarm_actions : can(regex("^arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9]{12}:.+$", arn))])
    error_message = "alarm_actions must contain only ARNs (arn:aws:<service>:<region>:<account>:<resource>)."
  }
}

variable "tags" {
  description = "Custom tags merged onto all created resources."
  type        = map(string)
  default     = {}
}

variable "runtime_topic_names" {
  description = "Map of SNS topic name to the topic name used in the block runtime config (for example orders-decided = \"orders.decided\"). Topics not listed keep their SNS name as key in block_transport_config. Each runtime name must stand for a single target topic ARN: two target topics with the same SNS name (other region or account), or two topics mapped to the same runtime name, are rejected by a precondition on block_transport_config."
  type        = map(string)
  default     = {}
}
