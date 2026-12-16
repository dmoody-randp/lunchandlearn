variable "prefix" {
  description = "Name prefix shared by all LLM Arena stacks."
  type        = string
  default     = "llm-arena"
}

variable "region" {
  description = "AWS region of the site bucket, SSM parameters and the HTTP API."
  type        = string
  default     = "us-east-1"
}

variable "price_class" {
  description = "CloudFront price class."
  type        = string
  default     = "PriceClass_100"
}
