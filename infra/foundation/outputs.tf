output "account_id" {
  value = local.account_id
}

output "vpc_id" {
  value = aws_vpc.main.id
}

output "subnet_ids" {
  value = aws_subnet.public[*].id
}

output "contestant_sg_id" {
  value = aws_security_group.contestant.id
}

output "tasks_table_name" {
  value = aws_dynamodb_table.tasks.name
}

output "tasks_table_arn" {
  value = aws_dynamodb_table.tasks.arn
}

output "matches_table_name" {
  value = aws_dynamodb_table.matches.name
}

output "matches_table_arn" {
  value = aws_dynamodb_table.matches.arn
}

output "ratings_table_name" {
  value = aws_dynamodb_table.ratings.name
}

output "ratings_table_arn" {
  value = aws_dynamodb_table.ratings.arn
}

output "auth_tokens_table_name" {
  value = aws_dynamodb_table.auth_tokens.name
}

output "auth_tokens_table_arn" {
  value = aws_dynamodb_table.auth_tokens.arn
}

output "artifacts_bucket" {
  value = aws_s3_bucket.artifacts.bucket
}

output "artifacts_bucket_arn" {
  value = aws_s3_bucket.artifacts.arn
}

output "web_bucket" {
  value = aws_s3_bucket.web.bucket
}

output "web_bucket_arn" {
  value = aws_s3_bucket.web.arn
}

output "ecr_repository_url" {
  value = aws_ecr_repository.harness.repository_url
}

output "ecr_repository_arn" {
  value = aws_ecr_repository.harness.arn
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "ecs_cluster_arn" {
  value = aws_ecs_cluster.main.arn
}

output "contestant_task_role_arn" {
  value = aws_iam_role.contestant_task.arn
}

output "contestant_exec_role_arn" {
  value = aws_iam_role.contestant_exec.arn
}

output "contestant_log_group" {
  value = aws_cloudwatch_log_group.contestant.name
}
