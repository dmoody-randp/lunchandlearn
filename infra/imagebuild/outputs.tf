output "codebuild_project" {
  value = aws_codebuild_project.harness.name
}

output "source_bucket" {
  value = aws_s3_bucket.source.bucket
}

output "source_key" {
  value = local.source_key
}

output "log_group" {
  value = aws_cloudwatch_log_group.build.name
}
