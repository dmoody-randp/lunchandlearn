variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "prefix" {
  description = "Name prefix shared by every LLM Arena resource (SPEC section 2)."
  type        = string
  default     = "llm-arena"
}

variable "lambda_memory_mb" {
  description = "Memory for the API Lambda."
  type        = number
  default     = 256
}

variable "lambda_timeout_s" {
  description = "Timeout for the API Lambda (API Gateway caps HTTP API integrations at 30s)."
  type        = number
  default     = 29
}

variable "log_retention_days" {
  description = "CloudWatch log retention for the API Lambda."
  type        = number
  default     = 14
}
