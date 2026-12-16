variable "region" {
  type    = string
  default = "us-east-1"
}

variable "prefix" {
  type    = string
  default = "llm-arena"
}

variable "log_retention_days" {
  type    = number
  default = 14
}
