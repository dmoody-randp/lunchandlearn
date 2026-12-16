variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "prefix" {
  description = "Name prefix for all resources (deterministic names in SPEC section 3 assume llm-arena)."
  type        = string
  default     = "llm-arena"
}

variable "image_tag" {
  description = "Tag of the llm-arena-harness image run by contestant tasks."
  type        = string
  default     = "latest"
}

variable "contestant_cpu" {
  description = "Fargate CPU units for each contestant task (1024 = 1 vCPU)."
  type        = number
  default     = 1024
}

variable "contestant_memory" {
  description = "Fargate memory (MiB) for each contestant task."
  type        = number
  default     = 2048
}

variable "contestant_timeout_seconds" {
  description = "Upper bound for one contestant runTask.sync state (task timeout_s max 900 plus startup and check)."
  type        = number
  default     = 1800
}

variable "log_retention_days" {
  description = "Retention for the Lambda and state machine log groups."
  type        = number
  default     = 14
}
