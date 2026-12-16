variable "prefix" {
  description = "Name prefix (deterministic names assume the default)."
  type        = string
  default     = "llm-arena"
}

variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "image_tag" {
  description = "Tag pushed to the harness ECR repository (matches infra/orchestration var.image_tag)."
  type        = string
  default     = "latest"
}

variable "base_image" {
  description = "Base image for the harness Dockerfile. Defaults to the Docker Official Image mirrored on ECR Public so CodeBuild never hits Docker Hub anonymous pull limits."
  type        = string
  default     = "public.ecr.aws/docker/library/python:3.12-slim"
}
