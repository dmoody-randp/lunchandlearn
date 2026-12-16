variable "prefix" {
  description = "Name prefix for all resources (deterministic names in SPEC section 3 assume the default)."
  type        = string
  default     = "llm-arena"
}

variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "vpc_cidr" {
  description = "CIDR block for the contestant VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "log_retention_days" {
  description = "Retention for the contestant CloudWatch log group."
  type        = number
  default     = 14
}

variable "artifacts_expiration_days" {
  description = "Days after which objects in the artifacts bucket expire."
  type        = number
  default     = 30
}
