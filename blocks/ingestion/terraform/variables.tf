variable "subscription_name" {
  description = "Logical subscription name matching ingestion configuration."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{0,40}$", var.subscription_name))
    error_message = "subscription_name must start with lowercase alphanumeric and use hyphens only."
  }
}

variable "name_prefix" {
  description = "Optional environment prefix for all queue and policy names."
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
    error_message = "profile must be one of dev, standard, or production."
  }
}

variable "input_topics" {
  description = "Map of short logical names to existing standard SNS topic ARNs and optional per-topic queue overrides. FIFO topics and queues are not supported: the block relies on at-least-once delivery plus the idempotency block."
  type = map(object({
    topic_arn                  = string
    visibility_timeout_seconds = optional(number)
    max_receive_count          = optional(number)
    message_retention_seconds  = optional(number)
    dlq_retention_seconds      = optional(number)
    receive_wait_time_seconds  = optional(number)
    delay_seconds              = optional(number)
    create_dlq                 = optional(bool)
    dead_letter_target_arn     = optional(string)
    filter_policy              = optional(string)
    filter_policy_scope        = optional(string)
  }))

  validation {
    condition     = length(var.input_topics) > 0 && alltrue([for k in keys(var.input_topics) : can(regex("^[A-Za-z0-9_-]+$", k))])
    error_message = "Provide at least one input topic with keys matching [A-Za-z0-9_-]+."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : can(regex("^arn:aws[a-z-]*:sns:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,256}$", cfg.topic_arn))])
    error_message = "input_topics[*].topic_arn must be a full SNS topic ARN (arn:aws:sns:<region>:<account>:<topic>); wildcards and FIFO topics are not accepted."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.dead_letter_target_arn == null ? true : can(regex("^arn:aws[a-z-]*:sqs:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,80}$", cfg.dead_letter_target_arn))])
    error_message = "input_topics[*].dead_letter_target_arn must be a standard SQS queue ARN (arn:aws:sqs:<region>:<account>:<queue>)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.visibility_timeout_seconds == null ? true : (cfg.visibility_timeout_seconds >= 0 && cfg.visibility_timeout_seconds <= 43200 && floor(cfg.visibility_timeout_seconds) == cfg.visibility_timeout_seconds)])
    error_message = "input_topics[*].visibility_timeout_seconds must be an integer from 0 to 43200 (SQS visibility timeout limit)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.max_receive_count == null ? true : (cfg.max_receive_count >= 1 && cfg.max_receive_count <= 1000 && floor(cfg.max_receive_count) == cfg.max_receive_count)])
    error_message = "input_topics[*].max_receive_count must be an integer from 1 to 1000 (SQS redrive limit)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.message_retention_seconds == null ? true : (cfg.message_retention_seconds >= 60 && cfg.message_retention_seconds <= 1209600 && floor(cfg.message_retention_seconds) == cfg.message_retention_seconds)])
    error_message = "input_topics[*].message_retention_seconds must be an integer from 60 to 1209600 (SQS retention limit)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.dlq_retention_seconds == null ? true : (cfg.dlq_retention_seconds >= 60 && cfg.dlq_retention_seconds <= 1209600 && floor(cfg.dlq_retention_seconds) == cfg.dlq_retention_seconds)])
    error_message = "input_topics[*].dlq_retention_seconds must be an integer from 60 to 1209600 (SQS retention limit)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.receive_wait_time_seconds == null ? true : (cfg.receive_wait_time_seconds >= 0 && cfg.receive_wait_time_seconds <= 20 && floor(cfg.receive_wait_time_seconds) == cfg.receive_wait_time_seconds)])
    error_message = "input_topics[*].receive_wait_time_seconds must be an integer from 0 to 20 (SQS long polling limit)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.delay_seconds == null ? true : (cfg.delay_seconds >= 0 && cfg.delay_seconds <= 900 && floor(cfg.delay_seconds) == cfg.delay_seconds)])
    error_message = "input_topics[*].delay_seconds must be an integer from 0 to 900 (SQS delivery delay limit)."
  }

  validation {
    condition     = alltrue([for cfg in values(var.input_topics) : cfg.filter_policy_scope == null ? true : contains(["MessageAttributes", "MessageBody"], cfg.filter_policy_scope)])
    error_message = "input_topics[*].filter_policy_scope must be MessageAttributes or MessageBody."
  }
}

variable "output_topic_arns" {
  description = "Optional list of output SNS topic ARNs the ingestion block is permitted to publish to."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for arn in var.output_topic_arns : can(regex("^arn:aws[a-z-]*:sns:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,256}$", arn))])
    error_message = "output_topic_arns must contain only full SNS topic ARNs (arn:aws:sns:<region>:<account>:<topic>); wildcards and FIFO topics are not accepted."
  }
}

variable "visibility_timeout_seconds" {
  description = "Default visibility timeout override across queues in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.visibility_timeout_seconds == null ? true : (var.visibility_timeout_seconds >= 0 && var.visibility_timeout_seconds <= 43200 && floor(var.visibility_timeout_seconds) == var.visibility_timeout_seconds)
    error_message = "visibility_timeout_seconds must be an integer from 0 to 43200 (SQS visibility timeout limit)."
  }
}

variable "max_receive_count" {
  description = "Default redrive max receive count override before routing to DLQ."
  type        = number
  default     = null

  validation {
    condition     = var.max_receive_count == null ? true : (var.max_receive_count >= 1 && var.max_receive_count <= 1000 && floor(var.max_receive_count) == var.max_receive_count)
    error_message = "max_receive_count must be an integer from 1 to 1000 (SQS redrive limit)."
  }
}

variable "message_retention_seconds" {
  description = "Default main queue message retention override in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.message_retention_seconds == null ? true : (var.message_retention_seconds >= 60 && var.message_retention_seconds <= 1209600 && floor(var.message_retention_seconds) == var.message_retention_seconds)
    error_message = "message_retention_seconds must be an integer from 60 to 1209600 (SQS retention limit)."
  }
}

variable "dlq_retention_seconds" {
  description = "Default DLQ message retention override in seconds."
  type        = number
  default     = null

  validation {
    condition     = var.dlq_retention_seconds == null ? true : (var.dlq_retention_seconds >= 60 && var.dlq_retention_seconds <= 1209600 && floor(var.dlq_retention_seconds) == var.dlq_retention_seconds)
    error_message = "dlq_retention_seconds must be an integer from 60 to 1209600 (SQS retention limit)."
  }
}

variable "receive_wait_time_seconds" {
  description = "Default SQS long polling wait time override in seconds 0 to 20."
  type        = number
  default     = null

  validation {
    condition     = var.receive_wait_time_seconds == null ? true : (var.receive_wait_time_seconds >= 0 && var.receive_wait_time_seconds <= 20 && floor(var.receive_wait_time_seconds) == var.receive_wait_time_seconds)
    error_message = "receive_wait_time_seconds must be an integer from 0 to 20 (SQS long polling limit)."
  }
}

variable "delay_seconds" {
  description = "Default delivery delay for messages in seconds."
  type        = number
  default     = 0

  validation {
    condition     = var.delay_seconds >= 0 && var.delay_seconds <= 900 && floor(var.delay_seconds) == var.delay_seconds
    error_message = "delay_seconds must be an integer from 0 to 900 (SQS delivery delay limit)."
  }
}

variable "max_message_size" {
  description = "Maximum SQS message size in bytes 1024 to 262144."
  type        = number
  default     = 262144

  validation {
    condition     = var.max_message_size >= 1024 && var.max_message_size <= 262144 && floor(var.max_message_size) == var.max_message_size
    error_message = "max_message_size must be an integer from 1024 to 262144 bytes (the block and SNS reject larger messages)."
  }
}

variable "create_dlq" {
  description = "Default toggle to provision a dead-letter queue per input topic. A topic with create_dlq = false must set dead_letter_target_arn (an existing DLQ): every queue has a dead-letter path."
  type        = bool
  default     = true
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

variable "create_iam_policy" {
  description = "Create least-privilege IAM policy for consuming queues and publishing output topics."
  type        = bool
  default     = true
}

variable "iam_policy_path" {
  description = "IAM path for generated policy."
  type        = string
  default     = "/"
}

variable "enable_alarms" {
  description = "Override CloudWatch DLQ depth alarm creation."
  type        = bool
  default     = null
}

variable "alarm_actions" {
  description = "ARNs notified by the DLQ alarms (for example an SNS topic). Required when alarms are enabled, which the production profile does by default."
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
  description = "Map of SNS topic name to the topic name used in the block runtime config (for example orders-decided = \"orders.decided\"). Topics not listed keep their SNS name as key in block_transport_config. Each runtime name must stand for a single input queue and a single output topic ARN: two input_topics entries on the same SNS topic, or two topics mapped to the same runtime name, are rejected by a precondition on block_transport_config."
  type        = map(string)
  default     = {}
}
